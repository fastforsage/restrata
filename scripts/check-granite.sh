#!/usr/bin/env bash
# Isolated, diagnostic-only comparison; never changes the production image or model files.
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE="${GRANITE_SERVICE:-restrata}"
GPU_IMAGE="${GRANITE_GPU_IMAGE:-restrata-granite-trace:local}"
CPU_IMAGE="${GRANITE_CPU_IMAGE:-restrata-granite-reference:local}"
MODEL="${GRANITE_MODEL:-/models/granite-4.0-h-small-Q4_K_M.gguf}"
command -v docker >/dev/null || { echo 'Docker не найден' >&2; exit 1; }
command -v python3 >/dev/null || { echo 'Python 3 не найден' >&2; exit 1; }
if [[ "${1:-}" == "--acceptance" && $# == 1 ]]; then
    exec python3 "$ROOT/scripts/check-granite-acceptance.py"
fi
if [[ "${1:-}" == "--analyze" ]]; then
    [[ $# == 2 && -f "$2/cpu.log" && -f "$2/gpu.log" ]] || {
        echo "Использование: $0 --analyze /путь/к/логам" >&2; exit 2;
    }
    LOGS="$(cd -- "$2" && pwd)"
    # Uses the already-built GPU image only for its Python and GGUF reader.
    # Model and logs are mounted read-only; no GPU or production restart.
    exec docker run --rm --volumes-from "$SERVICE:ro" \
        -v "$LOGS:/trace:ro" -v "$ROOT/scripts/analyze-granite-matvec.py:/analyze.py:ro" \
        -e PYTHONPATH=/workspace/engine/third_party/strata-gguf-py -e OPENBLAS_NUM_THREADS=1 \
        --entrypoint /workspace/.venv/bin/python "$GPU_IMAGE" \
        /analyze.py "$MODEL" /trace/cpu.log /trace/gpu.log
fi
MODE=trace
if [[ $# == 1 && "$1" == "--long" ]]; then MODE=long
elif [[ $# == 1 && "$1" == "--lifecycle" ]]; then MODE=lifecycle
elif [[ $# == 1 && "$1" == "--overnight" ]]; then MODE=overnight
elif [[ $# == 1 && "$1" == "--prefix" ]]; then MODE=prefix
elif [[ $# == 1 && "$1" == "--full" ]]; then MODE=full
elif [[ $# == 1 && "$1" == "--all" ]]; then MODE=all
elif [[ $# == 1 && "$1" == "--api-isolated" ]]; then MODE=api
elif [[ $# == 1 && "$1" == "--tokenizer" ]]; then MODE=tokenizer
elif [[ $# == 1 && "$1" == "--compare-text" ]]; then MODE=text
elif [[ $# != 0 ]]; then echo "Неизвестные аргументы" >&2; exit 2
fi
RUNNING="$(docker inspect -f '{{.State.Running}}' "$SERVICE")"
case "$RUNNING" in true|false) ;; *) echo 'Не удалось определить состояние сервиса' >&2; exit 1 ;; esac
LOGDIR="$(mktemp -d "${TMPDIR:-/tmp}/restrata-granite-check.XXXXXXXX")"
NAME="restrata-granite-check-${LOGDIR##*.}"
echo "Логи: $LOGDIR"
if [[ "${RESTRATA_GRANITE_ACCEPTANCE_REUSE:-}" == 1 && ( "$MODE" == text || "$MODE" == api ) ]]; then
    # Set only by the acceptance orchestrator after its successful --all build.
    # Fail closed: never fall back to a missing image or stop the service first.
    docker image inspect "$CPU_IMAGE" "$GPU_IMAGE" >/dev/null || {
        echo 'Ошибка: собранные диагностические образы отсутствуют; сервис не остановлен.' >&2; exit 1;
    }
    echo 'Повторно используются диагностические образы, собранные в этом acceptance-запуске.'
else
    echo 'Сборка диагностических образов; сервис пока не останавливается...'
    if [[ "$MODE" != lifecycle ]]; then
        docker build -f "$ROOT/dev/Dockerfile.granite-reference" -t "$CPU_IMAGE" "$ROOT" >"$LOGDIR/build.log" 2>&1 || {
            echo 'Сборка эталона не удалась; последние строки:' >&2; tail -n 60 "$LOGDIR/build.log" >&2; exit 1;
        }
    fi
    docker build -f "$ROOT/Dockerfile" -t "$GPU_IMAGE" "$ROOT" >"$LOGDIR/gpu-build.log" 2>&1 || {
        echo 'Сборка GPU-образа не удалась; последние строки:' >&2; tail -n 60 "$LOGDIR/gpu-build.log" >&2; exit 1;
    }
fi
if [[ "$MODE" == api || "$MODE" == tokenizer ]]; then
    echo 'Проверка dbrx tokenizer по реальному GGUF против llama.cpp; сервис не останавливается...'
    python3 "$ROOT/scripts/check-granite-tokenizer.py" "$SERVICE" "$GPU_IMAGE" "$CPU_IMAGE" "$MODEL"
    if [[ "$MODE" == tokenizer ]]; then echo "Логи сборки: $LOGDIR"; exit 0; fi
fi
restore=0
cleanup() {
    local rc=$?
    trap - EXIT INT TERM
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    if (( restore )); then
        echo 'Восстанавливаю сервис...'
        if ! docker start "$SERVICE"; then
            echo "ОШИБКА: не удалось запустить $SERVICE. Выполни: docker start $SERVICE" >&2
            rc=1
        fi
    fi
    echo "Полные логи: $LOGDIR"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [[ "$RUNNING" == true ]]; then
    # Arm restoration first: even an interrupted stop may have stopped the service.
    restore=1
    echo 'Временно останавливаю сервис...'
    docker stop "$SERVICE" >/dev/null
fi

if [[ "$MODE" == text ]]; then
    echo 'CPU/GPU: top-10 для одинаковых русских и английских запросов...'
    timeout 43200 python3 "$ROOT/scripts/check-granite-text-parity.py" \
        "$SERVICE" "$GPU_IMAGE" "$CPU_IMAGE" "$MODEL" "$NAME" "$LOGDIR"
    exit 0
fi

if [[ "$MODE" == api ]]; then
    echo 'Изолированный API/UI probe: без опубликованного порта и с read-only пользовательскими томами...'
    timeout 7200 docker run --name "$NAME" --rm --device=/dev/kfd --device=/dev/dri \
        --volumes-from "$SERVICE:ro" -e RESTRATA_EXPERIMENTAL_GRANITE=1 \
        -v "$ROOT/scripts/granite-api-probe.py:/granite-api-probe.py:ro" \
        --entrypoint /workspace/.venv/bin/python "$GPU_IMAGE" /granite-api-probe.py "$MODEL"
    exit 0
fi

if [[ "$MODE" == prefix ]]; then
    echo 'GPU: сравнение повторного префикса со свежим процессом...'
    timeout 7200 python3 "$ROOT/scripts/check-granite-overnight.py" \
        "$SERVICE" "$GPU_IMAGE" "$CPU_IMAGE" "$MODEL" "$NAME" "$LOGDIR" --prefix-only
    exit 0
fi

if [[ "$MODE" == lifecycle || "$MODE" == overnight || "$MODE" == full || "$MODE" == all ]]; then
    echo 'GPU: последовательные запросы A, B, A в одном процессе (greedy)...'
    if ! printf '%s\n' 'GEN 8 temperature=0 1,2' 'GEN 8 temperature=0 345,286,1763' \
        'GEN 8 temperature=0 1,2' 'QUIT' | timeout 1800 docker run -i --name "$NAME" --rm \
        --device=/dev/kfd --device=/dev/dri --volumes-from "$SERVICE:ro" \
        -e RESTRATA_EXPERIMENTAL_GRANITE=1 --entrypoint /usr/local/bin/strata-poly "$GPU_IMAGE" \
        --model "$MODEL" --serve --max-context 128 --window 1 --no-draft \
        >"$LOGDIR/serve.log" 2>"$LOGDIR/serve-stderr.log"; then
        echo 'Ошибка GPU или тайм-аут; последние строки:' >&2
        tail -n 30 "$LOGDIR/serve.log" "$LOGDIR/serve-stderr.log" >&2; exit 1
    fi
    python3 "$ROOT/scripts/check-granite-lifecycle.py" "$LOGDIR/serve.log"
    [[ "$MODE" == overnight || "$MODE" == full || "$MODE" == all ]] || exit 0
fi

if [[ "$MODE" == long || "$MODE" == overnight || "$MODE" == full || "$MODE" == all ]]; then
    echo 'CPU: greedy-продолжение до 16 токенов (может занять значительное время)...'
    if ! timeout 10800 docker run --name "$NAME" --rm --volumes-from "$SERVICE:ro" \
        "$CPU_IMAGE" "$MODEL" --greedy 16 >"$LOGDIR/cpu.log" 2>&1; then
        echo 'Ошибка CPU, последние строки:' >&2; tail -n 60 "$LOGDIR/cpu.log" >&2; exit 1
    fi
    FOLLOW="$(python3 "$ROOT/scripts/compare-granite-long.py" --sequence "$LOGDIR/cpu.log")"
    COUNT="$(awk -F, '{print NF}' <<<"$FOLLOW")"
    echo "GPU: те же $COUNT токенов; последовательность CPU: $FOLLOW"
    if ! timeout 3600 docker run --name "$NAME" --rm --device=/dev/kfd --device=/dev/dri \
        --volumes-from "$SERVICE:ro" -e RESTRATA_EXPERIMENTAL_GRANITE=1 \
        --entrypoint /usr/local/bin/strata-poly "$GPU_IMAGE" \
        --model "$MODEL" --tokens 1,2 --follow "$FOLLOW" --top-probs 10 \
        --max-new "$COUNT" --max-context 128 --window 1 --no-draft >"$LOGDIR/gpu.log" 2>&1; then
        echo 'Ошибка GPU, последние строки:' >&2; tail -n 60 "$LOGDIR/gpu.log" >&2; exit 1
    fi
    python3 "$ROOT/scripts/compare-granite-long.py" "$LOGDIR/cpu.log" "$LOGDIR/gpu.log"
    if [[ "$MODE" == overnight || "$MODE" == full || "$MODE" == all ]]; then
        echo 'GPU: проверки текста, русского, длинной генерации и повторного префикса...'
        timeout 21600 python3 "$ROOT/scripts/check-granite-overnight.py" \
            "$SERVICE" "$GPU_IMAGE" "$CPU_IMAGE" "$MODEL" "$NAME" "$LOGDIR"
    fi
    if [[ "$MODE" == full || "$MODE" == all ]]; then
        echo 'GPU: расширенная проверка длинного контекста и состояния...'
        timeout 64800 python3 "$ROOT/scripts/check-granite-deep.py" \
            "$SERVICE" "$GPU_IMAGE" "$CPU_IMAGE" "$MODEL" "$NAME" "$LOGDIR"
    fi
    if [[ "$MODE" == all ]]; then
        echo 'GPU: разнообразные длинные запросы и повторное использование префикса...'
        timeout 129600 python3 "$ROOT/scripts/check-granite-stress.py" \
            "$SERVICE" "$GPU_IMAGE" "$CPU_IMAGE" "$MODEL" "$NAME" "$LOGDIR"
    fi
    exit 0
fi

echo 'CPU: загрузка и проверка модели (может занять несколько минут)...'
if docker run --name "$NAME" --rm --volumes-from "$SERVICE:ro" -e RESTRATA_GRANITE_TRACE=1 \
    "$CPU_IMAGE" "$MODEL" >"$LOGDIR/cpu.log" 2>&1; then
    grep '^after .* top ' "$LOGDIR/cpu.log" || { echo 'CPU не вывел распределения' >&2; exit 1; }
else
    rc=$?; echo "CPU завершился с кодом $rc:" >&2; tail -n 60 "$LOGDIR/cpu.log" >&2; exit "$rc"
fi

echo 'GPU: проверка тех же токенов...'
if docker run --name "$NAME" --rm --device=/dev/kfd --device=/dev/dri \
    --volumes-from "$SERVICE:ro" -e RESTRATA_EXPERIMENTAL_GRANITE=1 -e RESTRATA_GRANITE_TRACE=1 \
    --entrypoint /usr/local/bin/strata-poly "$GPU_IMAGE" \
    --model "$MODEL" --tokens 1,2 --follow 345,286 --top-probs 10 \
    --max-new 2 --max-context 128 --window 1 --no-draft >"$LOGDIR/gpu.log" 2>&1; then
    grep -E '^(top |prompt |strata-poly: loaded|345,286$)' "$LOGDIR/gpu.log" || {
        echo 'GPU не вывел результаты' >&2; exit 1;
    }
else
    rc=$?; echo "GPU завершился с кодом $rc:" >&2; tail -n 60 "$LOGDIR/gpu.log" >&2; exit "$rc"
fi
echo 'Сравнение послойных снимков:'
python3 "$ROOT/scripts/compare-granite-trace.py" "$LOGDIR/cpu.log" "$LOGDIR/gpu.log"
echo 'Диагностика завершена. Пришли этот вывод; это не проверка качества модели.'
