# Karton Motion Studio

Локальная основа монтажной студии для Windows: разбор видео, русские словные
субтитры, рекламная анимация, маски, генерация музыки и проверяемый экспорт.
Медиа, модели, личные настройки и результаты остаются на машине.

Работает путь до локального чернового рилса. Автоматический смысловой отбор и маски
требуют ручной проверки; это ещё не полностью автоматический коммерческий MVP.
Последнее указание пользователя принято: erid отсутствует в конфиге, кадре и проверках.

## Запуск в PowerShell

Нужны Python 3.11, git, FFmpeg/ffprobe. Ollama нужен для локальных предложений,
GPU — для музыкального worker. Глобальное изменение ExecutionPolicy не требуется.

```powershell
Set-Location -LiteralPath 'E:\CHAT GPT PRO PRO PRO\karton-motion-studio'
& .\scripts\setup.ps1
# Заполнить source в config.yaml. Относительные пути — от папки конфига.
& .\.venv\Scripts\python.exe scripts\prepare_models.py
& .\.venv\Scripts\python.exe -m karton_motion doctor
& .\.venv\Scripts\python.exe -m karton_motion validate --config config.yaml
& .\.venv\Scripts\python.exe -m karton_motion analyze --config config.yaml
& .\.venv\Scripts\python.exe -m karton_motion plan --config config.yaml
& .\.venv\Scripts\python.exe -m karton_motion privacy-plan --config config.yaml
# Проверить/исправить local/masks.json на всём выходном интервале.
& .\.venv\Scripts\python.exe -m karton_motion render --config config.yaml
& .\.venv\Scripts\python.exe -m karton_motion qa --config config.yaml
```

Демо уже настроено локально. `local/editorial.json` — предварительная разметка;
если этот файл существует, analyze использует его. При ошибке автоматического
выбора сохраняется `local/selection-proposal.json`; невалидный ответ модели
не считается готовым таймлайном. Камерные склейки не считаются отдельными рилсами.

## Просмотр

```powershell
& .\.venv\Scripts\python.exe -m karton_motion motion-preview --config config.yaml --at 30
& .\.venv\Scripts\python.exe -m karton_motion motion-preview --config config.yaml --at 30 --telegram
& .\.venv\Scripts\python.exe -m karton_motion motion-preview --config config.yaml --at 30 --template editorial
& .\.venv\Scripts\python.exe -m karton_motion motion-preview --config config.yaml --at 30 --template action
```

Откройте `previews/motion/index.html`, `previews/motion-telegram/index.html`
или `previews/reels/reel-01/index.html`. Для другого времени motion-preview
нужна локальная оценка безопасной фоновой области (`scripts/inspect_local.py`).

Рилс содержит `video.mp4`, `master.mp4`, `cover.jpg`, `timeline.json`, `hooks.json`,
`storyboard.md`, `scenes.json`, `captions.srt/json`, `masks.json`, `adspec.json`,
`render_report.json`, `qa_report.json`. Master содержит те же маски и не содержит рекламы.

`render --production` проверяет подтверждение оффера/бренд-ассетов и просмотр масок.
Production пишет в `out/`, черновик — в `previews/`. Техническая проверка сама
не присваивает publish-ready: смысл, приватность и полный просмотр остаются отдельными проверками.

## Локальная музыка

```powershell
& .\scripts\setup_music.ps1
& .\local\music-env\Scripts\python.exe scripts\generate_music.py --duration 12 --output previews\music\calm.wav
```

В config.yaml: `music.backend: ace_step`, `model_dir: models/ace-step-v1`,
`model_license_confirmed: true` после проверки точной лицензии. Для библиотеки:
`backend: library`, локальный `track`, `rights_confirmed: true`, `license_reference`.
При недоступной генерации библиотека используется только если явно настроена
и подтверждены права. `none` оставляет исходный звук. Облачного fallback нет.

Музыка нормализуется к −18 LUFS до приглушения под речь, микс — к проектному
ориентиру −16 LUFS. Перед AAC оставлен запас пика; итоговый файл измеряется отдельно.
Желаемый темп и измеренный BPM разделены, слабая периодичность даёт BPM null.

## Проверки

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
& .\.venv\Scripts\python.exe scripts\offline_check.py
```

Offline-check блокирует внешние сокеты процесса Python и запускает ASR с промахом
кэша. Сетевые адаптеры Windows и другие приложения остаются без изменений.
Music worker блокирует все сетевые соединения на время inference.

`.gitignore` исключает config.yaml, data/models/cache/previews/out/local, медиа,
веса, окружения и секреты. Никогда не добавляйте их через `git add -f`.

Подробнее: [архитектура и оставшаяся работа](docs/architecture.md),
[фактические проверки](docs/validation.md), [зависимости](docs/dependencies.md).
