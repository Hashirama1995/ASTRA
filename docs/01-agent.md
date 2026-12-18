# Локальный агент OpenCode

## 1. Подготовь каталог

Все примеры предполагают `A:\local_inf` с этими скриптами. Нужны Windows PowerShell, NVIDIA-драйвер и Python 3.10+ для запускателя. На этом ПК уже есть Python 3.14. Если на другом ПК Python отсутствует, скачай **Windows embeddable package (64-bit)** и распакуй содержимое в `scripts\tools\python`, чтобы там лежал `python.exe`. Скрипт проверяет эту папку перед поиском Python в `PATH`. Создай рабочий каталог на диске с достаточным запасом места. [Официальные загрузки Python для Windows](https://www.python.org/downloads/windows/)

```powershell
Set-Location 'A:\local_inf'
nvidia-smi
```

## 2. Установи агент и модель

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-LocalAI.ps1 -Component Agent
```

Установщик использует лежащие в проекте архивы и веса, сверяет SHA-256 и загружает отсутствующие файлы. На чистом ПК нужна загрузка около 20 ГБ. Можно заранее положить скачанные файлы с исходными именами в `A:\local_inf\downloaded` и вызвать ту же команду. Если соединение оборвалось, повторный запуск продолжит файл `.part`. Если сервер перестал отдавать части, скачай полный файл браузером прямо в `downloaded`.

- OpenCode `v2.5.1`, файл `opencode-windows-x64.zip`, распаковывается в `02-opencode\runtime`. [Релиз OpenCode](https://github.com/anomalyco/opencode/releases/tag/v2.5.1)
- llama.cpp `b12973`, файлы `llama-b12973-bin-win-cuda-12.4-x64.zip` и `cudart-llama-bin-win-cuda-12.4-x64.zip`, собираются в `01-local-llm\runtime`. [Релиз llama.cpp](https://github.com/ggml-org/llama.cpp/releases/tag/b12973)
- `Qwen3.8-27B-Q4_K_M.gguf` лежит в `01-local-llm\models`. [Файл модели](https://huggingface.co/ggml-org/Qwen3.8-27B-GGUF/blob/main/Qwen3.8-27B-Q4_K_M.gguf)

## 3. Запусти OpenCode

Для реального проекта сначала помести его в отдельную папку под `A:\local_inf`. Для первой сессии можно оставить пример ниже без `-Project`.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\LocalAI.ps1 Agent
# Или выбрать уже существующий проект
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\LocalAI.ps1 Agent -Project 'A:\local_inf\projects\MyProject'
```

OpenCode читает настройки из `opencode.json`. Локальный провайдер использует `http://127.0.0.1:9931/v1` и `qwen3.8-27b`. Запускатель создаёт ключ в `.local-ai\llama.key` и передаёт его в окружение OpenCode. Храни этот файл у себя. Для браузерного чата llama.cpp открой [127.0.0.1:9931](http://127.0.0.1:9931) и введи ключ, если интерфейс его запросит.

По умолчанию агент запускается с **32K**. Для коротких задач и экономии VRAM есть `-Context 8192`. Для длинных логов и задач, где нужно удержать больше кода в одном запросе, есть `-Context 65536`. Лимит включает инструкции, историю, вывод инструментов и сам ответ. OpenCode получает соответствующий лимит вместе с выбранным профилем. [Параметры llama-server b12973](https://github.com/ggml-org/llama.cpp/blob/b12973/tools/server/README.md)

Дождись завершения текущего задания перед сменой профиля. `-Switch` остановит текущий сервер и запустит выбранный. Чтобы продолжить диалог, снова выбери его через `/sessions`.

```powershell
# Перейти на 64K
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\LocalAI.ps1 Agent -Context 65536 -Switch

# Вернуться к 32K
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\LocalAI.ps1 Agent -Switch
```

После открытия старой беседы проверь выбранную модель через `/models`. Для профиля 32K выбирай `qwen`, для 64K — `qwen-64k`, для 8K — `qwen-8k`. [Замеры длинной задачи на 64K](03-verification.md#профиль-64k-на-длинной-задаче)

## 4. Пользуйся навыками и запускай автоматизации

Штатные действия агента включают поиск, чтение и правку файлов, запуск команд и загрузку навыка через инструмент `skill`. В `.opencode\skills` лежат три коротких руководства. Можно попросить явно загрузить `unity-csharp`, `git-review` или `powershell-automation`. [Формат навыков OpenCode](https://opencode.ai/docs/skills/)

Интерактивная сессия по умолчанию запрашивает подтверждение команд оболочки. Для постоянной автоматизации разреши только конкретную проверенную команду в настройках доверенного проекта. Настройки запрещают внешние провайдеры, веб-инструменты и выход файловых инструментов за границы рабочего проекта. Команды оболочки выполняются с полномочиями твоего пользователя, поэтому проверяй их перед подтверждением. [Разрешения OpenCode](https://opencode.ai/docs/permissions/)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\LocalAI.ps1 Run -Prompt 'Прочитай проект и кратко объясни, как запустить его тесты.'
```

Для проверки связки с чистого запуска выполни `Agent -ServeOnly`, затем `CheckAgent`. `CheckAgent` создаёт изолированную папку в `02-opencode\checks`, проверяет точное чтение, загрузку навыка, правку кода и запуск двух тестов. При необходимости останови режим через `Stop`.

Для первой реальной задачи в Unity используй тестовый проект внутри рабочего каталога. Попроси загрузить `unity-csharp`, исправить небольшое поведение и запустить один существующий тест Edit Mode. Укажи путь к установленной версии редактора и попроси сохранить XML и лог внутри проекта. Зависимости и запуск самого Unity Editor на этой машине в ходе настройки не проверялись.
