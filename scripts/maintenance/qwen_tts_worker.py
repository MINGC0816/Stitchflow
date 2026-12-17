"""Local Qwen3-TTS (CustomVoice or reference voice) batch synthesis, run in deps/qwen-tts-env.

Input (stdin, JSON): {"model_dir", "speaker", "instruct", "items": [{"text", "out"}]}
Writes one WAV per item and prints one JSON line per finished item.
The model is loaded once per batch; runs fully offline on the local GPU.
"""
import json
import os
import sys


def main():
    os.environ.setdefault('PYTORCH_CUDA_ALLOC_CONF', 'expandable_segments:True')
    request = json.loads(sys.stdin.read())
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    reference = request.get('reference')
    model = None
    if torch.cuda.is_available():
        try:
            model = Qwen3TTSModel.from_pretrained(request['model_dir'], device_map='cuda:0', dtype=torch.bfloat16)
        except torch.cuda.OutOfMemoryError:
            if not reference:
                raise
    if model is None:
        if not reference:
            raise RuntimeError('Qwen3-TTS 需要可用的 NVIDIA CUDA GPU')
        import gc
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        torch.set_num_threads(min(torch.get_num_threads(), 8))
        model = Qwen3TTSModel.from_pretrained(request['model_dir'], device_map='cpu', dtype=torch.float32)

    reference_text = request.get('reference_text') or None
    prompt = model.create_voice_clone_prompt(
        ref_audio=reference, ref_text=reference_text, x_vector_only_mode=not reference_text
    ) if reference else None

    for item in request['items']:
        if prompt is not None:
            wavs, sr = model.generate_voice_clone(
                text=item['text'],
                language='Chinese',
                voice_clone_prompt=prompt,
                non_streaming_mode=True,
                do_sample=True,
                temperature=0.8,
                top_p=0.95,
                top_k=50,
                repetition_penalty=1.05,
                subtalker_dosample=True,
                subtalker_temperature=0.8,
                subtalker_top_p=0.95,
                subtalker_top_k=50,
            )
        else:
            wavs, sr = model.generate_custom_voice(
                text=item['text'],
                language='Chinese',
                speaker=request['speaker'],
                instruct=request.get('instruct') or None,
                non_streaming_mode=True,
            )
        waveform = wavs[0]
        sf.write(item['out'], waveform, sr)
        print(json.dumps({'out': item['out'], 'seconds': round(len(waveform) / sr, 3)}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
