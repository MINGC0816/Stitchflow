"""Two-stage GPU studio speech isolation & enhancement for Blogger Explainer.

Stage 1: torchaudio HDEMUCS_HIGH_MUSDB_PLUS (strips in-store instruments/music)
Stage 2: ClearVoice MossFormer2_SE_48K (strips residual shop singing, room reverb & ambient chatter)
Stage 3: Warm, silky, de-harished broadcast vocal mastering (48kHz stereo PCM WAV)
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CV_DIR = PROJECT_ROOT / "models" / "clearvoice"
TORCH_CACHE = PROJECT_ROOT / "models" / "torch_cache"


def _run_hdemucs_chunked(in_44k: Path, out_44k: Path, device: str) -> None:
    os.environ["TORCH_HOME"] = str(TORCH_CACHE)
    TORCH_CACHE.mkdir(parents=True, exist_ok=True)
    bundle = torchaudio.pipelines.HDEMUCS_HIGH_MUSDB_PLUS
    model = bundle.get_model().to(device).eval()
    vocals_idx = model.sources.index("vocals")

    wav_np, sr = sf.read(str(in_44k), dtype="float32")
    if wav_np.ndim == 1:
        wav_np = np.stack([wav_np, wav_np], axis=-1)
    total_n = wav_np.shape[0]
    chunk_n = sr * 12
    overlap_n = sr * 1
    step_n = max(sr, chunk_n - overlap_n)

    out_acc = np.zeros((total_n, 2), dtype=np.float32)
    weight_acc = np.zeros((total_n, 1), dtype=np.float32)

    with torch.no_grad():
        pos = 0
        while pos < total_n:
            end = min(total_n, pos + chunk_n)
            seg = wav_np[pos:end]
            pad_n = 0
            if seg.shape[0] < sr:
                pad_n = sr - seg.shape[0]
                seg = np.pad(seg, ((0, pad_n), (0, 0)))
            t_seg = torch.from_numpy(seg.T.copy()).unsqueeze(0).to(device)
            ref = t_seg.mean(0)
            mean_v = ref.mean()
            std_v = ref.std() + 1e-8
            est = model((t_seg - mean_v) / std_v)
            voc = (est[0, vocals_idx] * std_v + mean_v).cpu().numpy().T
            if pad_n:
                voc = voc[:-pad_n]
            L = voc.shape[0]
            w = np.ones((L, 1), dtype=np.float32)
            if pos > 0:
                fl = min(overlap_n, L // 2)
                w[:fl, 0] = np.linspace(0.0, 1.0, fl, dtype=np.float32)
            if end < total_n:
                fl = min(overlap_n, L // 2)
                w[-fl:, 0] = np.linspace(1.0, 0.0, fl, dtype=np.float32)
            out_acc[pos:end] += voc * w
            weight_acc[pos:end] += w
            if end >= total_n:
                break
            pos += step_n

    out_acc /= np.maximum(weight_acc, 1e-6)
    sf.write(str(out_44k), np.clip(out_acc, -1.0, 1.0), sr, subtype="PCM_16")
    del model
    if device == "cuda":
        torch.cuda.empty_cache()


def _run_mossformer2_chunked(in_48k: Path, out_48k: Path, tdp: Path) -> None:
    CV_DIR.mkdir(parents=True, exist_ok=True)
    prev_cwd = os.getcwd()
    os.chdir(CV_DIR)
    try:
        from clearvoice import ClearVoice

        cv = ClearVoice(task="speech_enhancement", model_names=["MossFormer2_SE_48K"])
        wav_np, sr = sf.read(str(in_48k), dtype="float32")
        if wav_np.ndim > 1:
            wav_np = wav_np.mean(axis=1)
        total_n = wav_np.shape[0]
        chunk_n = sr * 20
        overlap_n = sr * 1
        step_n = max(sr, chunk_n - overlap_n)

        out_acc = np.zeros(total_n, dtype=np.float32)
        weight_acc = np.zeros(total_n, dtype=np.float32)

        pos = 0
        c_idx = 0
        while pos < total_n:
            end = min(total_n, pos + chunk_n)
            seg = wav_np[pos:end]
            pad_n = 0
            if seg.shape[0] < sr:
                pad_n = sr - seg.shape[0]
                seg = np.pad(seg, (0, pad_n))
            c_in = tdp / f"mf_in_{c_idx}.wav"
            c_out = tdp / f"mf_out_{c_idx}.wav"
            sf.write(str(c_in), np.clip(seg, -1.0, 1.0), sr, subtype="PCM_16")
            res = cv(input_path=str(c_in), online_write=False)
            cv.write(res, output_path=str(c_out))
            est, _ = sf.read(str(c_out), dtype="float32")
            if est.ndim > 1:
                est = est.mean(axis=1)
            c_in.unlink(missing_ok=True)
            c_out.unlink(missing_ok=True)
            if pad_n:
                est = est[:-pad_n]
            target_len = end - pos
            if len(est) > target_len:
                est = est[:target_len]
            elif len(est) < target_len:
                est = np.pad(est, (0, target_len - len(est)))
            w = np.ones(target_len, dtype=np.float32)
            if pos > 0:
                fl = min(overlap_n, target_len // 2)
                w[:fl] = np.linspace(0.0, 1.0, fl, dtype=np.float32)
            if end < total_n:
                fl = min(overlap_n, target_len // 2)
                w[-fl:] = np.linspace(1.0, 0.0, fl, dtype=np.float32)
            out_acc[pos:end] += est * w
            weight_acc[pos:end] += w
            c_idx += 1
            if end >= total_n:
                break
            pos += step_n

        out_acc /= np.maximum(weight_acc, 1e-6)
        sf.write(str(out_48k), np.clip(out_acc, -1.0, 1.0), sr, subtype="PCM_16")
    finally:
        os.chdir(prev_cwd)
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def enhance_file(source: Path, out_wav: Path, ffmpeg_bin: str = "ffmpeg") -> None:
    device = "cuda" if torch.cuda.is_available() else "cpu"
    with tempfile.TemporaryDirectory(prefix="blogger-se-") as td:
        tdp = Path(td)
        in_44k = tdp / "in_44k.wav"
        hd_44k = tdp / "hd_44k.wav"
        hd_48k = tdp / "hd_48k.wav"
        mf_48k = tdp / "mf_48k.wav"

        subprocess.run(
            [ffmpeg_bin, "-nostdin", "-v", "error", "-y", "-i", str(source), "-vn",
             "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(in_44k)],
            check=True,
        )
        _run_hdemucs_chunked(in_44k, hd_44k, device)
        subprocess.run(
            [ffmpeg_bin, "-nostdin", "-v", "error", "-y", "-i", str(hd_44k),
             "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(hd_48k)],
            check=True,
        )
        _run_mossformer2_chunked(hd_48k, mf_48k, tdp)

        # Warm, silky, de-harished broadcast vocal mastering (cuts phone-mic harshness, levels evenly)
        smooth_af = (
            "highpass=f=75,"
            "equalizer=f=220:t=q:w=1.0:g=1.4,"
            "equalizer=f=2800:t=q:w=1.5:g=-2.2,"
            "equalizer=f=5200:t=q:w=1.8:g=-1.8,"
            "highshelf=f=9000:g=-1.5,"
            "acompressor=threshold=-21dB:ratio=2.4:attack=15:release=220:knee=6:makeup=2,"
            "aresample=48000,aformat=channel_layouts=stereo"
        )
        subprocess.run(
            [ffmpeg_bin, "-nostdin", "-v", "error", "-y", "-i", str(mf_48k),
             "-af", smooth_af, "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out_wav)],
            check=True,
        )


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("Usage: blogger_vocal_enhance.py <source_video> <output_wav> [ffmpeg_bin]")
    enhance_file(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else "ffmpeg")
