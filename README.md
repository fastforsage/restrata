# restrata-gfx906

**restrata** = «re-» (rebuilt / retrofitted / revived) + **Strata**: движок PolyStrata (`strata-poly`),
пересобранный под AMD **gfx906** (Instinct **MI50 / MI60**, **Radeon VII** — wave64, Vega 20) поверх
патченного ROCm 10.1 от [mixa3607](https://github.com/mixa3607/ML-gfx906)
(`mixa3607/rocm-gfx906:10.1-complete`).

Готовый образ опубликован в Docker Hub:
**[`fastforsage/restrata-gfx906:latest`](https://hub.docker.com/r/fastforsage/restrata-gfx906)**

📖 **Полное руководство (включая настройку Btrfs без сжатия/CoW и подключение агентов):** **[`INSTALL.md`](./INSTALL.md)**

---

## Быстрая установка «в одну команду» (MI50 16 ГБ + 32 ГБ RAM + Btrfs `/home/admin/models`)

Скрипты автоматически подхватывают subvolume `/home/admin/models` (или `~/models`), включают на нём `chattr +C` (`NODATACOW` — гарантированно отключает сжатие Btrfs даже при `compress-force=zstd`, а также CoW-фрагментацию SQLite), качают **`Ornith-1.5-35B-A3B-APEX-MTP-I-Quality` (23.7 ГБ)** напрямую без дублей в `~/.cache` и запирают эксперты в VRAM + RAM (`0 Б/с` чтений с диска):

```bash
git clone https://github.com/fastforsage/restrata.git
cd restrata
./install.sh
```

*(При низкой скорости с Hugging Face: `HF_ENDPOINT=https://hf-mirror.com ./install.sh`.)*

---

## Управление и проверка (`./manage.sh`)

```bash
./manage.sh status       # статус контейнера, /health, загрузка VRAM, VmLck в RAM и флаги Btrfs (+C)
./manage.sh btrfs-check  # проверка +C (NODATACOW), compression=none и экстентов в /home/admin/models
./manage.sh btrfs-fix    # переписать сжатый .gguf без сжатия и reflink (если копировали вручную)
./manage.sh disk-check   # проверка отсутствия чтений с SSD во время генерации (0 КиБ)
./manage.sh test         # тестовый запрос на русский кодинг и замер скорости (ток/с)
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
install.sh                     # установка "под ключ" (проверки + Btrfs NOCOW + модель + контейнер + тест)
manage.sh                      # управление сервисом, замер ток/с, проверка VmLck/Btrfs/диска, смена моделей
scripts/download-model.sh      # прямая докачиваемая загрузка в /home/admin/models без кэша в ~/.cache
scripts/btrfs-helper.sh        # автонастройка и диагностика Btrfs (+C NODATACOW, compression=none)
.env.example                   # готовый профиль под MI50 16 ГБ + 32 ГБ RAM и /home/admin/models
INSTALL.md                     # подробная инструкция по установке и подключению кодинг-агентов
docker-compose.run.yml         # готовый Docker Compose для fastforsage/restrata-gfx906:latest
Dockerfile                     # multi-stage сборка поверх mixa3607/rocm-gfx906:10.1-complete
entrypoint.sh                  # entrypoint по умолчанию (автоизвлечение токенизатора + запуск server.py)
strata-tiel.json               # пример ручного JSON-конфига strata-poly
gfx906-restrata.patch          # патч совместимости strata-poly с wave64 gfx906 (CMake, hip_compat, v_dot4_i32_i8)
build.sh                       # локальная сборка образа через Docker (GPU не требуется)
.github/workflows/build.yml    # CI: сборка, smoke-тест бинаря и публикация в Docker Hub
```
