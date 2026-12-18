"""Generate and verify one 1024px PNG with the installed Z-Image-Turbo workflow."""

import json
from pathlib import Path
import struct
import subprocess
import sys
import time
import urllib.request

from local_ai import COMFY, HTTP, PORT, probe


def api(path, body=None):
    url = f'http://127.0.0.1:{PORT["image"]}{path}'
    request = urllib.request.Request(url)
    if body is not None:
        request.data = json.dumps(body).encode('utf-8')
        request.add_header('Content-Type', 'application/json')
    with HTTP.open(request, timeout=15) as result:
        return json.load(result)


def workflow(text):
    def node(class_type, **inputs):
        return {'class_type': class_type, 'inputs': inputs}

    return {
        '28': node('UNETLoader', unet_name='z_image_turbo_bf16.safetensors', weight_dtype='default'),
        '30': node('CLIPLoader', clip_name='qwen_3_4b.safetensors', type='lumina2', device='default'),
        '29': node('VAELoader', vae_name='ae.safetensors'),
        '27': node('CLIPTextEncode', text=text, clip=['30', 0]),
        '33': node('ConditioningZeroOut', conditioning=['27', 0]),
        '13': node('EmptySD3LatentImage', width=1024, height=1024, batch_size=1),
        '11': node('ModelSamplingAuraFlow', model=['28', 0], shift=3),
        '3': node('KSampler', model=['11', 0], positive=['27', 0], negative=['33', 0],
                  latent_image=['13', 0], seed=8193090, steps=8, cfg=1, sampler_name='res_multistep',
                  scheduler='simple', denoise=1),
        '8': node('VAEDecode', samples=['3', 0], vae=['29', 0]),
        '9': node('SaveImage', images=['8', 0], filename_prefix='local-ai-check/z-image'),
    }


def vram_used():
    result = subprocess.check_output(['nvidia-smi', '--query-gpu=memory.used',
                                      '--format=csv,noheader,nounits'], text=True, timeout=5)
    return int(result.splitlines()[0])


def main():
    if not probe('image'):
        raise RuntimeError('Start ComfyUI with LocalAI.ps1 Image before the check.')
    text = ' '.join(sys.argv[1:]) or ('A small orange enamel camping mug on a wooden windowsill, '
                                      'pine forest and mountain lake in morning mist, editorial photography')
    stats = api('/system_stats')
    device = stats['devices'][0]['name']
    if 'cuda' not in device.lower():
        raise RuntimeError(f'ComfyUI is not using CUDA: {device}')
    peak = vram_used()
    start = time.monotonic()
    prompt_id = api('/prompt', {'prompt': workflow(text)})['prompt_id']
    while time.monotonic() - start < 600:
        result = api(f'/history/{prompt_id}').get(prompt_id)
        peak = max(peak, vram_used())
        if result:
            if not result['status']['completed'] or result['status']['status_str'] != 'success':
                raise RuntimeError(json.dumps(result['status'], ensure_ascii=False))
            output = result['outputs']['9']['images'][0]
            folder = COMFY / 'output'
            image = (folder / output['subfolder'] / output['filename']).resolve()
            if not image.is_relative_to(folder):
                raise RuntimeError('Unexpected output directory.')
            with image.open('rb') as file:
                header = file.read(24)
            if header[:8] != b'\x89PNG\r\n\x1a\n' or struct.unpack('>II', header[16:24]) != (1024, 1024):
                raise RuntimeError(f'Expected a PNG of size 1024x1024: {image}')
            print(f'PASS: {image}')
            print(f'{device}. Elapsed {time.monotonic() - start:.1f} s. Sampled GPU peak: {peak} MiB.')
            return
        time.sleep(1)
    raise RuntimeError(f'Generation timed out. Check ComfyUI history for {prompt_id}.')


if __name__ == '__main__':
    try:
        main()
    except urllib.error.HTTPError as error:
        raise SystemExit(error.read().decode('utf-8', errors='replace')) from error
