# Зависимости и источники

Проверено 29.09.2026. Версии окружений зафиксированы в `requirements.lock.txt`
и `requirements.music.lock.txt`. Медиа/веса не отправляются в GitHub.

| Компонент | Выбор и источник |
|---|---|
| faster-whisper | 1.2.1, MIT; small weights revision `536b0662742c02347bc0e980a01041f333bce120`. [Код](https://github.com/SYSTRAN/faster-whisper), [веса](https://huggingface.co/Systran/faster-whisper-small). |
| Qwen3.5 | Локальный Ollama 9B GGUF Q4_K_M; [модель](https://huggingface.co/Qwen/Qwen3.5-9B), Apache-2.0. Digest сохранён локально. |
| ACE-Step v1 | Код `1bee4c9f5b43e30995f8d4d33b3919197ce1bd68`; веса `82cd0d7b6322bd28cd4e830fe675ddb6180ce36c`, Apache-2.0. [Код](https://github.com/ace-step/ACE-Step), [веса](https://huggingface.co/ACE-Step/ACE-Step-v1-3.5B). Доступ открыт. |
| ACE-Step 1.5 | [Windows-зависимости](https://github.com/ace-step/ACE-Step-1.5/blob/main/pyproject.toml) используют CUDA 12.8. Здесь выбран v1 worker с PyTorch 2.6.0/cu124 без обновления драйвера. |
| Stable Audio Open | [Модель](https://huggingface.co/stabilityai/stable-audio-open-1.0) и [лицензия](https://huggingface.co/stabilityai/stable-audio-open-1.0/blob/main/LICENSE.md) проверены. Есть gated-условия, ограничения музыкального качества. Не установлена. |
| Remotion | [Условия](https://www.remotion.dev/docs/license) рассмотрены. Не используется; renderer — Pillow + FFmpeg без Node/Chromium. |

Установленный FFmpeg содержит `--enable-gpl --enable-version3 --enable-libx264`.
Бинарники не включены в репозиторий. Распространение продукта с чужими бинарниками
и весами требует учёта их условий и уведомлений; «open source» этого не заменяет.

Whisper по умолчанию CPU/int8. На данной Anaconda раннее подключение системной
`msvcp140.dll` устранило конфликт со старой приватной библиотекой. Это действует
только в процессе Python и не меняет системные файлы.

GPU выбирается по UUID `nvidia-smi`, чтобы CUDA-порядок не перепутал RTX 2070 SUPER
и RTX 3060 Ti. Тяжёлые модели запускаются последовательно. Heroes V не включён
в рекламный микс и не используется для обучения.
