# Генерация изображений в ComfyUI

## 1. Установи портативный пакет и модель

```powershell
Set-Location 'A:\local_inf'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-LocalAI.ps1 -Component Image
```

Установщик берёт архив и веса из `downloaded` или скачивает их, проверяет SHA-256 и раскладывает по папкам. Для `.7z` он использует консольный `7zr.exe` в `scripts\tools`. ComfyUI содержит собственные Python и PyTorch. Базовый пакет проверен с драйвером NVIDIA 621.47. [Официальная инструкция ComfyUI Portable](https://docs.comfy.org/installation/comfyui_portable_windows) · [Релиз ComfyUI v0.48.0](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.48.0) · [Релиз 7-Zip 26.06](https://github.com/ip7z/7zip/releases/tag/26.06)

Если скачиваешь вручную, сохраняй файлы с исходными именами прямо в `A:\local_inf\downloaded`. Затем повтори команду установки. Полный набор занимает около 23 ГБ при загрузке, плюс около 4,6 ГБ после распаковки архива.

| Файл | Куда установится | Ссылка |
|---|---|---|
| `ComfyUI_windows_portable_nvidia.7z` | `03-comfyui\downloads`, содержимое в `03-comfyui\runtime` | [Архив](https://github.com/Comfy-Org/ComfyUI/releases/download/v0.48.0/ComfyUI_windows_portable_nvidia.7z) |
| `z_image_turbo_bf16.safetensors` | `03-comfyui\models\diffusion_models` | [Веса генератора](https://huggingface.co/Comfy-Org/Z-Image-Turbo/resolve/main/split_files/diffusion_models/z_image_turbo_bf16.safetensors) |
| `qwen_3_4b.safetensors` | `03-comfyui\models\text_encoders` | [Текстовый энкодер](https://huggingface.co/Comfy-Org/Z-Image-Turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors) |
| `ae.safetensors` | `03-comfyui\models\vae` | [VAE](https://huggingface.co/Comfy-Org/Z-Image-Turbo/resolve/main/split_files/vae/ae.safetensors) |
| `7zr.exe` | `scripts\tools` | [Портативная распаковка](https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe) |

**Зачем здесь Qwen3 4B.** Изображение строит Z-Image-Turbo. Qwen3 4B преобразует текст промпта в последовательность векторов, которые ожидает генератор, а VAE преобразует результат в пиксели. Qwen3.8 27B работает в llama.cpp как модель OpenCode и выдаёт текст и запросы инструментов. Это разные веса и разные интерфейсы. [Штатная схема Z-Image-Turbo](https://docs.comfy.org/tutorials/image/z-image/z-image-turbo)

## 2. Запусти и сделай первую картинку

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\LocalAI.ps1 Image
```

Если работает агент, закончи его задачу и повтори команду с `-Switch`. Открой [127.0.0.1:8188](http://127.0.0.1:8188). В списке шаблонов выбери **Z-Image-Turbo: Text to Image**. При необходимости импортируй установленный JSON `03-comfyui\runtime\python_embeded\Lib\site-packages\comfyui_workflow_templates_json\templates\image_z_image_turbo.json`. Оставь разрешение 1024×1024, batch 1 и 8 шагов, впиши промпт и нажми **Queue**. PNG появятся в `03-comfyui\output`.

Для автоматической проверки через локальный API используй `CheckImage`. Скрипт собирает такой же граф из штатных узлов, отправляет его локально и проверяет PNG 1024×1024. Он сохраняет файл в `03-comfyui\output\local-ai-check` и печатает время и измеренный пик VRAM. [API ComfyUI](https://docs.comfy.org/development/comfyui-server/comms_routes)

## 3. Настрой по доступной памяти

Первый холодный прогон на RTX 3090 занял **13,6 с**, измеренный пик по `nvidia-smi` **20 791 МиБ**. Хорошая отправная точка для этой машины — штатное управление памятью, 1024×1024 и batch 1. При нехватке VRAM закончи активное задание, запусти `Image -LowVram -Switch` и повтори запрос. Режим `-LowVram` может увеличить время генерации. Измеряй его отдельно, если он понадобится. [Флаги запуска ComfyUI](https://docs.comfy.org/development/comfyui-server/startup-flags)

При переходе к агенту дождись сохранения PNG, затем используй `Agent -Switch`. Для завершения работы используй `Stop`.

## 4. Первый кадр для книги по двум референсам

Для этого workflow нужны [веса FLUX.2 Klein 4B Distilled](https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8/blob/main/flux-2-klein-4b-fp8.safetensors) в `03-comfyui\models\diffusion_models` и [VAE FLUX.2](https://huggingface.co/Comfy-Org/flux2-dev/blob/main/split_files/vae/flux2-vae.safetensors) в `03-comfyui\models\vae`. Энкодер используется тот же, что у Z-Image-Turbo, `qwen_3_4b.safetensors`.

1. Запусти `LocalAI.ps1 Image`. Если работает агент, закончи его задачу и добавь `-Switch`.
2. Открой [ComfyUI](http://127.0.0.1:8188) и выбери `book-flux-4b-two-references` в **Workflows**. Тот же [workflow JSON](../03-comfyui/user/default/workflows/book-flux-4b-two-references.json) можно открыть через `Ctrl+O`.
3. В **Персонаж · Image 1** загрузи картинку героя. В **Стиль · Image 2** загрузи иллюстрацию с нужной палитрой и фактурой. Формат кадра следует за пропорциями первой картинки, поэтому по возможности заранее подготовь её под формат иллюстрации.
4. В блоке **Иллюстрация для книги** измени описание сцены в конце промпта. Первые предложения задают, какие черты взять из каждого референса. Нажми `Ctrl+Enter`. PNG сохранится в `03-comfyui\output\book`.

Этот workflow использует ветку с двумя референсами из штатного шаблона **FLUX.2 [Klein] 4B Distilled: Image Edit**. [Гайд по штатному workflow](https://docs.comfy.org/tutorials/flux/flux-2-klein#flux2-klein-4b-distilled-image-edit)

### Проверка стиля на Кайе

Для сцены у двери библиотеки я сравнил три прогона на одном seed. По сходству с референсами выбрал [редактирование исходного портрета](../03-comfyui/output/book/style-check/portrait-edit_00001_.png). В кадре сохранились красные глаза и веснушки, проявились фактура плаща, вышивка и приглушённый свет. Ракурс изменился на поясной, дальнее крыло оказалось за кадром. [Стиль первым референсом](../03-comfyui/output/book/style-check/style-first_00001_.png) и [перерисовка готового кадра](../03-comfyui/output/book/style-check/repaint_00001_.png) сохранены для сравнения.

Открой [workflow для Кайи](../03-comfyui/user/default/workflows/book-flux-4b-kaiya-painterly.json). В нём уже выбраны обе картинки, промпт проверенного кадра и его seed. Для следующей сцены измени фразы про действие, место, ракурс и освещение, сохранив описание внешности и манеры отрисовки.
