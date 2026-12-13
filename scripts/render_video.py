"""Motor limpio Edición LITE (GitHub / Portafolio Universitario).

Características y límites de la edición gratuita LITE:
- Conectado automáticamente a `scripts/hardware_checker.py` para adaptar
  Chromium WebGL, encoder FFmpeg y Whisper int8 al hardware del usuario.
- Solo formato vertical Short (1080x1920 @ 60 fps).
- Duración máxima estricta de 30.0 segundos por video.
- Paleta cian fija (#00F5D4) y solo 2 primitivas 3D básicas ('cubo' y 'placa').
- Configuración de marca simplificada en `config.json` (`handle`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any

import edge_tts
import numpy as np
import soundfile as sf
import torch
import whisper
import whisper.model as whisper_model
from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hardware_checker  # noqa: E402

CONFIG_PATH = ROOT_DIR / "config.json"
TEMPLATE_PATH = ROOT_DIR / "plantillas" / "hud_short.html"
SFX_DIR = ROOT_DIR / "assets" / "sfx"
FONTS_DIR = ROOT_DIR / "assets" / "fonts"
LIBS_DIR = ROOT_DIR / "assets" / "libs"
TEMP_DIR = ROOT_DIR / "temp"
OUTPUT_DIR = ROOT_DIR / "output"

MAX_LITE_DURATION_SEC = 30.0
ALLOWED_PRIMITIVES = {"cubo", "placa"}
SAMPLE_RATE = 48000
TARGET_FPS = 60
WIDTH = 1080
HEIGHT = 1920
DEFAULT_VOICE = "es-MX-JorgeNeural"


def load_lite_config(cfg_path: Path | None = None) -> dict[str, str]:
    target = cfg_path or CONFIG_PATH
    if not target.is_file():
        return {"handle": "@tu_canal"}
    data = json.loads(target.read_text(encoding="utf-8"))
    handle = str(data.get("handle") or "@tu_canal").strip() or "@tu_canal"
    return {"handle": handle}


def load_or_detect_hardware(save_profile: bool = True) -> dict[str, Any]:
    """Use `hardware_checker.py` to select hardware profile without touching user config."""
    profile_path = (TEMP_DIR / "hardware_profile.json") if save_profile else None
    report = hardware_checker.detect_hardware_profile(save_path=profile_path)
    return report


def validate_lite_script(script_data: dict[str, Any]) -> None:
    fmt = str(script_data.get("formato") or "short").lower().strip()
    if fmt != "short":
        raise ValueError(
            f"[LITE] El formato '{fmt}' no está disponible en la edición LITE (solo 1080x1920). "
            "Actualiza a la versión PRO para YouTube horizontal 16:9."
        )
    declared_dur = script_data.get("duracion_max")
    if isinstance(declared_dur, (int, float)) and float(declared_dur) > MAX_LITE_DURATION_SEC:
        raise ValueError(
            f"[LITE] Duración solicitada ({declared_dur:.1f}s) excede el límite gratuito de "
            f"{MAX_LITE_DURATION_SEC:.0f}s. Actualiza a la versión PRO para Shorts de 45s+ y videos largos."
        )
    scenes = list(script_data.get("escenas") or [])
    if not scenes:
        raise ValueError("[LITE] El guion no contiene la lista 'escenas'.")
    for idx, sc in enumerate(scenes, start=1):
        if not str(sc.get("narracion") or "").strip():
            raise ValueError(f"[LITE] Escena {idx} requiere 'narracion'.")
        m3d = sc.get("modelo_3d") or {"tipo": "cubo"}
        tipo = str(m3d.get("tipo") or "cubo").lower().strip()
        if tipo not in ALLOWED_PRIMITIVES:
            raise ValueError(
                f"[LITE] Escena {idx} solicita modelo '{tipo}', pero LITE solo incluye 'cubo' y 'placa'. "
                "Actualiza a la versión PRO para Chibi-Voxel 3D, desarmes y modelos detallados."
            )


async def _tts_to_mp3(text: str, out_mp3: Path, voice: str) -> None:
    comm = edge_tts.Communicate(text=text, voice=voice, rate="+23%", pitch="-5Hz")
    await comm.save(str(out_mp3))


def _decode_mono_48k(src: Path) -> np.ndarray:
    wav_tmp = src.with_suffix(".wav")
    subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(wav_tmp)],
        check=True,
    )
    data, _ = sf.read(wav_tmp, dtype="float32")
    return data if data.ndim == 1 else np.mean(data, axis=1)


def _synthesize_scenes(scenes: list[dict[str, Any]], work_dir: Path, voice: str) -> tuple[np.ndarray, Path, list[dict[str, Any]]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    gap = np.zeros(int(SAMPLE_RATE * 0.05), dtype=np.float32)
    parts: list[np.ndarray] = []
    timeline: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, sc in enumerate(scenes):
        mp3 = work_dir / f"scene_{idx:02d}.mp3"
        asyncio.run(_tts_to_mp3(str(sc["narracion"]).strip(), mp3, voice))
        audio = _decode_mono_48k(mp3)
        dur = len(audio) / SAMPLE_RATE
        start = cursor
        end = start + dur
        parts.append(audio)
        if idx < len(scenes) - 1:
            parts.append(gap)
            end += len(gap) / SAMPLE_RATE
        cursor = end
        timeline.append({**sc, "start": round(start, 3), "end": round(end, 3)})
    full = np.concatenate(parts)
    nar_wav = work_dir / "narration.wav"
    sf.write(nar_wav, full, SAMPLE_RATE, subtype="PCM_16")
    return full, nar_wav, timeline


def _transcribe_words(nar_wav: Path, cpu_threads: int) -> list[dict[str, Any]]:
    os.environ["OMP_NUM_THREADS"] = str(cpu_threads)
    torch.set_num_threads(cpu_threads)
    if "onednn" in torch.backends.quantized.supported_engines:
        torch.backends.quantized.engine = "onednn"
    model = whisper.load_model("base", device="cpu")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        qmodel = torch.ao.quantization.quantize_dynamic(model, {torch.nn.Linear}, dtype=torch.qint8)
    result = qmodel.transcribe(str(nar_wav), language="es", word_timestamps=True, fp16=False)
    words: list[dict[str, Any]] = []
    for seg in result.get("segments", []):
        for w in seg.get("words", []):
            txt = str(w.get("word", "")).strip()
            if txt:
                words.append({"text": txt, "start": float(w["start"]), "end": float(w["end"])})
    return words


def _build_subtitles(words: list[dict[str, Any]], scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    idx = 0
    while idx < len(words):
        group = words[idx: idx + 4]
        mid = (group[0]["start"] + group[-1]["end"]) / 2
        kws = []
        for sc in scenes:
            if sc["start"] <= mid <= sc["end"]:
                kws = [str(k).lower() for k in (sc.get("keywords_cian") or [])]
                break
        styled = []
        for w in group:
            clean = re.sub(r"[^\wáéíóúüñ]", "", w["text"].lower())
            styled.append({
                "text": w["text"],
                "start": round(w["start"], 3),
                "end": round(w["end"], 3),
                "style": "cyan" if clean and clean in kws else "normal",
            })
        chunks.append({"start": styled[0]["start"], "end": styled[-1]["end"], "words": styled})
        idx += 4
    return chunks


def _mix_audio(nar: np.ndarray, scenes: list[dict[str, Any]], out_wav: Path, total_sec: float) -> Path:
    n_samples = int(np.ceil(total_sec * SAMPLE_RATE))
    stereo = np.zeros((n_samples, 2), dtype=np.float32)
    nar_len = min(len(nar), n_samples)
    stereo[:nar_len, 0] += nar[:nar_len] * 0.92
    stereo[:nar_len, 1] += nar[:nar_len] * 0.92

    bg, _ = sf.read(SFX_DIR / "pulso_bg.wav", dtype="float32")
    if bg.ndim == 1:
        bg = np.column_stack([bg, bg])
    bg_loop = np.tile(bg, ((n_samples // len(bg)) + 1, 1))[:n_samples] * 0.16
    stereo += bg_loop

    tick, _ = sf.read(SFX_DIR / "tick_hud.wav", dtype="float32")
    if tick.ndim == 1:
        tick = np.column_stack([tick, tick])
    for sc in scenes:
        pos = int(sc["start"] * SAMPLE_RATE)
        end = min(n_samples, pos + len(tick))
        if pos < n_samples:
            stereo[pos:end] += tick[:end - pos] * 0.42

    peak = float(np.max(np.abs(stereo)))
    if peak > 0.9:
        stereo *= 0.9 / peak
    sf.write(out_wav, stereo, SAMPLE_RATE, subtype="PCM_16")
    return out_wav


def render_lite_video(script_path: Path, output_path: Path | None = None, keep_temp: bool = False) -> Path:
    script_data = json.loads(script_path.read_text(encoding="utf-8"))
    validate_lite_script(script_data)
    cfg = load_lite_config()
    hw = load_or_detect_hardware(save_profile=True)
    hw_settings = hw["settings"]
    print(f"[LITE] Perfil hardware: {hw['profile']} | handle={cfg['handle']} | encoder={hw_settings['ffmpeg_encoder']}")

    ep_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(script_data.get("id") or script_path.stem)).strip("_") or "lite_short"
    work_dir = TEMP_DIR / ep_id
    out_mp4 = output_path or (OUTPUT_DIR / f"{ep_id}.mp4")

    nar, nar_wav, timeline = _synthesize_scenes(list(script_data["escenas"]), work_dir, DEFAULT_VOICE)
    total_sec = round(timeline[-1]["end"] + 0.35, 3)
    if total_sec > MAX_LITE_DURATION_SEC:
        if not keep_temp and work_dir.exists():
            shutil.rmtree(work_dir)
        raise RuntimeError(
            f"[LITE] AVISO: El audio generado dura {total_sec:.2f}s y supera el máximo gratuito de "
            f"{MAX_LITE_DURATION_SEC:.0f}s.\n"
            "Reduce tu guion a <= 30s o actualiza a la versión PRO (Shorts hasta 60s, YouTube 16:9, "
            "Chibi-Voxel 3D y paletas dinámicas)."
        )
    timeline[-1]["end"] = total_sec

    words = _transcribe_words(nar_wav, int(hw_settings["whisper_cpu_threads"]))
    subtitles = _build_subtitles(words, timeline)
    mix_wav = _mix_audio(nar, timeline, work_dir / "mix.wav", total_sec)

    payload = {
        "handle": cfg["handle"],
        "gpu_label": f"HW // {hw['profile']}",
        "lightweight_shadows": hw_settings["lightweight_shadows"],
        "fps": TARGET_FPS,
        "duration": total_sec,
        "scenes": timeline,
        "subtitles": subtitles,
    }

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "image2pipe", "-vcodec", "png", "-framerate", str(TARGET_FPS), "-i", "pipe:0",
        "-i", str(mix_wav),
        *hw_settings["ffmpeg_args"],
        "-c:a", "aac", "-ar", str(SAMPLE_RATE), "-b:a", "192k", "-movflags", "+faststart", "-shortest",
        str(out_mp4),
    ]

    total_frames = int(np.ceil(total_sec * TARGET_FPS))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=hw_settings["chromium_flags"])
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        page.goto(TEMPLATE_PATH.as_uri(), wait_until="load")
        page.evaluate("() => document.fonts.ready")
        page.evaluate("(d) => window.HUDShort.init(d)", payload)
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        try:
            for i in range(total_frames):
                page.evaluate("(t) => window.HUDShort.renderFrame(t)", i / TARGET_FPS)
                proc.stdin.write(page.screenshot(type="png"))
            proc.stdin.close()
            err = proc.stderr.read() if proc.stderr else b""
            if proc.wait() != 0:
                raise RuntimeError(f"FFmpeg falló: {err.decode('utf-8', 'replace')}")
        finally:
            if proc.poll() is None:
                proc.kill()
            browser.close()

    if not keep_temp and work_dir.exists():
        shutil.rmtree(work_dir)
    print(f"[OK] Short LITE exportado: {out_mp4} ({total_sec:.2f}s)")
    return out_mp4


def run_check() -> None:
    required = [
        CONFIG_PATH, TEMPLATE_PATH,
        LIBS_DIR / "three.min.js", LIBS_DIR / "gsap.min.js",
        FONTS_DIR / "Silkscreen-Regular.ttf", FONTS_DIR / "Silkscreen-Bold.ttf", FONTS_DIR / "SpaceGrotesk-Variable.ttf",
        SFX_DIR / "pulso_bg.wav", SFX_DIR / "tick_hud.wav",
    ]
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"[LITE] Faltan archivos requeridos: {missing}")

    # Validar bloqueo de duración > 30s y de modelos no básicos
    for bad_case in (
        {"formato": "short", "duracion_max": 35, "escenas": [{"narracion": "Excede 30s.", "modelo_3d": {"tipo": "cubo"}}]},
        {"formato": "largo", "escenas": [{"narracion": "Horizontal.", "modelo_3d": {"tipo": "cubo"}}]},
        {"formato": "short", "escenas": [{"narracion": "Chibi.", "modelo_3d": {"tipo": "chip_die"}}]},
    ):
        try:
            validate_lite_script(bad_case)
            raise AssertionError(f"Se esperaba rechazo LITE para: {bad_case}")
        except ValueError:
            pass

    hw = load_or_detect_hardware(save_profile=False)
    cfg = load_lite_config()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=hw["settings"]["chromium_flags"])
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        errs: list[str] = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(TEMPLATE_PATH.as_uri(), wait_until="load")
        page.evaluate("() => document.fonts.ready")
        page.evaluate(
            """([handle]) => window.HUDShort.init({
                handle,
                fps: 60,
                duration: 6.0,
                scenes: [
                    { start: 0, end: 3, etiqueta: 'PRIMITIVA // CUBO', modelo_3d: { tipo: 'cubo' }, tarjetas: [{ label: 'MODO', value: 'LITE' }] },
                    { start: 3, end: 6, etiqueta: 'PRIMITIVA // PLACA', modelo_3d: { tipo: 'placa' }, tarjetas: [{ label: 'MAX', value: '30s' }] }
                ],
                subtitles: []
            })""",
            [cfg["handle"]],
        )
        page.evaluate("() => window.HUDShort.renderFrame(1.0)")
        page.evaluate("() => window.HUDShort.renderFrame(4.0)")
        browser.close()
        if errs:
            raise RuntimeError(f"Errores JS en hud_short.html (LITE): {errs}")

    print(f"[CHECK LITE OK] handle={cfg['handle']} | perfil={hw['profile']} | primitivas=['cubo', 'placa'] | max={MAX_LITE_DURATION_SEC:.0f}s")


def main() -> int:
    parser = argparse.ArgumentParser(description="Motor LITE de Shorts verticales 1080x1920 (máx. 30s).")
    parser.add_argument("guion", nargs="?", help="Ruta al archivo JSON de guion.")
    parser.add_argument("--output", type=Path, default=None, help="Ruta de salida MP4.")
    parser.add_argument("--keep-temp", action="store_true", help="Conservar temp/.")
    parser.add_argument("--check", action="store_true", help="Verifica entorno LITE, restricciones y hardware_checker.")
    args = parser.parse_args()
    if args.check:
        run_check()
        return 0
    if not args.guion:
        print("Error: especifica un guion.json o usa --check.", file=sys.stderr)
        return 2
    render_lite_video(Path(args.guion).resolve(), output_path=args.output.resolve() if args.output else None, keep_temp=args.keep_temp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
