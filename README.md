# restrata-gfx906

**restrata** = «re-» (rebuilt / retrofitted / revived) + **Strata**: движок PolyStrata (`strata-poly`),
пересобранный под AMD **gfx906** (Instinct **MI50 / MI60**, **Radeon VII** — wave64, Vega 20) поверх
патченного ROCm 10.1 от [mixa3607](https://github.com/mixa3607/ML-gfx906)
(`mixa3607/rocm-gfx906:10.1-complete`).

Готовый образ опубликован в Docker Hub:
**[`fastforsage/restrata-gfx906:latest`](https://hub.docker.com/r/fastforsage/restrata-gfx906)**

📖 **Полное пошаговое руководство по установке и подключению агентов (Roo Code, Cline, Kilo, Claude Code, OpenCode, Aider):** **[`INSTALL.md`](./INSTALL.md)**

---

## Быстрая установка «в одну команду» (MI50 16 ГБ + 32 ГБ RAM)

По умолчанию скрипт настраивает сбалансированную модель для агентского кодинга на русском языке **`Ornith-1.5-35B-A3B-APEX-MTP-I-Quality` (23.7 ГБ, все 256 экспертов + MTP)**: ~11.4 ГБ горячих экспертов работают в HBM2 карты MI50, а оставшиеся ~10.2 ГБ запираются в системной RAM (`--lock-experts`) — **0 Б/с чтений с диска**.

```bash
git clone https://github.com/fastforsage/restrata.git
cd restrata
./install.sh
```

*(При низкой скорости с Hugging Face: `HF_ENDPOINT=https://hf-mirror.com ./install.sh`.)*

---

## Управление и проверка (`./manage.sh`)

```bash
./manage.sh status       # статус контейнера, /health, загрузка VRAM и залоченной RAM (VmLck)
./manage.sh test         # тестовый запрос на русский кодинг и замер скорости (ток/с)
./manage.sh disk-check   # проверка отсутствия чтений с SSD во время генерации (0 КиБ)
./manage.sh logs         # логи сервера в реальном времени
./manage.sh models       # список скачанных .gguf и текущая активная модель
./manage.sh switch nail  # скачать/переключить модель (ornith | nail | kat | tiel | Файл.gguf)
./manage.sh restart      # перезапуск после изменений в .env
./manage.sh stop         # плавная остановка с сохранением expert-profile.txt
```

После запуска сервис доступен на порту `8085`:
- **Web UI (чат)**: `http://<IP_хоста>:8085/`
- **Монитор запросов**: `http://<IP_хоста>:8085/api-monitor`
- **OpenAI API**: `http://<IP_хоста>:8085/v1` (`/v1/chat/completions`, `/v1/models`)
- **Anthropic API (Claude Code)**: `http://<IP_хоста>:8085` (`/v1/messages`)
- **Healthcheck**: `http://<IP_хоста>:8085/health`

---

## Структура репозитория

```text
install.sh                     # установка "под ключ" на хост с MI50 (проверки + модель + контейнер + тест)
manage.sh                      # управление сервисом, замер ток/с, проверка VmLck/диска, смена моделей
scripts/download-model.sh      # докачиваемая загрузка моделей с проверкой размера и SHA-256
.env.example                   # готовый профиль под MI50 16 ГБ + 32 ГБ RAM (128K контекст, --lock-experts)
INSTALL.md                     # подробная инструкция по установке и подключению кодинг-агентов
docker-compose.run.yml         # готовый Docker Compose для fastforsage/restrata-gfx906:latest
Dockerfile                     # multi-stage сборка поверх mixa3607/rocm-gfx906:10.1-complete
entrypoint.sh                  # entrypoint по умолчанию (автоизвлечение токенизатора + запуск server.py)
strata-tiel.json               # пример ручного JSON-конфига strata-poly
gfx906-restrata.patch          # патч совместимости strata-poly с wave64 gfx906 (CMake, hip_compat, v_dot4_i32_i8)
build.sh                       # локальная сборка образа через Docker (GPU не требуется)
.github/workflows/build.yml    # CI: сборка, smoke-тест бинаря и публикация в Docker Hub
```

---

## Локальная сборка образа (опционально, GPU не требуется)

```bash
./build.sh                       # соберёт restrata-gfx906:local
```
