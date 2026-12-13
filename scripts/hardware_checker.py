"""Verificador de hardware independiente para Bento HUD Engine (Lite / Pro).

Se ejecuta de forma autónoma (`python scripts/hardware_checker.py`) o es consultado
por `render_video.py` para adaptar Chromium WebGL, FFmpeg y Whisper al equipo actual.

Guarda el diagnóstico en `temp/hardware_profile.json` asignando uno de 4 perfiles:
  - ULTRA_INTEL_ARC   (Intel Core >= 12 hilos, Intel Arc/Xe D3D11, h264_qsv, >= 12 GB RAM)
  - NVIDIA_GPU        (GPU NVIDIA + WebGL hardware + h264_nvenc)
  - AMD_GPU           (GPU AMD/Radeon + WebGL hardware + h264_amf)
  - COMPATIBILITY_CPU (equipos de oficina, < 12 GB RAM o sin aceleración HW)
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE_PATH = ROOT_DIR / "temp" / "hardware_profile.json"

D3D11_GPU_FLAGS = [
    "--use-gl=angle",
    "--use-angle=d3d11",
    "--enable-webgl",
    "--ignore-gpu-blocklist",
    "--enable-gpu-rasterization",
    "--enable-zero-copy",
]

GL_COMPAT_FLAGS = [
    "--enable-webgl",
    "--ignore-gpu-blocklist",
]


def detect_cpu_info() -> dict[str, Any]:
    """Detect logical CPU thread count and model string without external tools."""
    logical_threads = os.cpu_count() or 1
    cpu_name = platform.processor() or "Unknown CPU"

    if platform.system() == "Windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if val:
                    cpu_name = str(val).strip()
        except Exception:
            pass
    elif Path("/proc/cpuinfo").is_file():
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.lower().startswith("model name"):
                    cpu_name = line.split(":", 1)[1].strip()
                    break
        except Exception:
            pass

    return {
        "name": cpu_name,
        "logical_threads": int(logical_threads),
        "architecture": platform.machine(),
    }


def detect_ram_gb() -> float:
    """Detect total installed physical RAM in GiB."""
    if platform.system() == "Windows":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024 ** 3), 2)
        except Exception:
            pass
    elif hasattr(os, "sysconf"):
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_size > 0:
                return round((pages * page_size) / (1024 ** 3), 2)
        except Exception:
            pass
    return 0.0


def probe_ffmpeg_encoders() -> dict[str, bool]:
    """Probe real encode capability for h264_qsv, h264_nvenc, h264_amf, and libx264."""
    probes: dict[str, list[str]] = {
        "h264_qsv": ["-c:v", "h264_qsv", "-global_quality", "20", "-look_ahead", "1", "-pix_fmt", "nv12"],
        "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "20", "-pix_fmt", "nv12"],
        "h264_amf": ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20"],
        "libx264": ["-c:v", "libx264", "-preset", "fast", "-crf", "21", "-pix_fmt", "yuv420p"],
    }
    results: dict[str, bool] = {}
    for name, enc_args in probes.items():
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x0A0E17:s=640x360:r=30:d=0.05",
            *enc_args,
            "-frames:v",
            "1",
            "-f",
            "null",
            "-",
        ]
        ok = False
        for _ in range(2):
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
                if proc.returncode == 0:
                    ok = True
                    break
            except Exception:
                pass
        results[name] = ok
    return results


def probe_webgl_gpu() -> dict[str, Any]:
    """Launch headless Chromium with D3D11/ANGLE flags and inspect real WebGL renderer."""
    info: dict[str, Any] = {
        "available": False,
        "is_hardware": False,
        "vendor": "",
        "renderer": "",
        "version": "",
        "error": None,
    }
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        info["error"] = f"Playwright no disponible: {exc}"
        return info

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=D3D11_GPU_FLAGS)
            context = browser.new_context(viewport={"width": 320, "height": 180})
            page = context.new_page()
            page.set_content("<canvas id='c' width='64' height='64'></canvas>")
            gl_data = page.evaluate(
                """() => {
                    const canvas = document.getElementById('c');
                    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
                    if (!gl) return { available: false, vendor: '', renderer: '', version: '' };
                    const ext = gl.getExtension('WEBGL_debug_renderer_info');
                    const vendor = ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR);
                    const renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
                    const version = gl.getParameter(gl.VERSION);
                    return {
                        available: true,
                        vendor: String(vendor || ''),
                        renderer: String(renderer || ''),
                        version: String(version || '')
                    };
                }"""
            )
            context.close()
            browser.close()

        renderer_low = str(gl_data.get("renderer", "")).lower()
        is_sw = any(
            marker in renderer_low
            for marker in ("swiftshader", "llvmpipe", "software", "microsoft basic render")
        )
        info.update(
            {
                "available": bool(gl_data.get("available")),
                "is_hardware": bool(gl_data.get("available")) and not is_sw,
                "vendor": str(gl_data.get("vendor", "")),
                "renderer": str(gl_data.get("renderer", "")),
                "version": str(gl_data.get("version", "")),
            }
        )
    except Exception as exc:
        info["error"] = str(exc)
    return info


def select_hardware_profile(
    cpu_info: dict[str, Any],
    ram_gb: float,
    gpu_info: dict[str, Any],
    encoders: dict[str, bool],
) -> dict[str, Any]:
    """Assign optimal execution profile from observed CPU, RAM, WebGL GPU, and FFmpeg encoders."""
    threads = int(cpu_info.get("logical_threads") or 1)
    renderer_low = f"{gpu_info.get('vendor', '')} {gpu_info.get('renderer', '')}".lower()
    hw_webgl = bool(gpu_info.get("is_hardware"))

    is_intel_arc_or_xe = (
        "intel" in renderer_low
        and any(tok in renderer_low for tok in ("arc", "xe", "iris", "d3d11"))
    )
    is_nvidia = any(tok in renderer_low for tok in ("nvidia", "geforce", "rtx", "gtx"))
    is_amd = "amd" in renderer_low or "radeon" in renderer_low

    if threads >= 12 and ram_gb >= 12.0 and hw_webgl and is_intel_arc_or_xe and encoders.get("h264_qsv"):
        return {
            "profile": "ULTRA_INTEL_ARC",
            "reason": "CPU >= 12 hilos, >= 12 GB RAM, WebGL D3D11 Intel Arc/Xe activo y FFmpeg h264_qsv operativo.",
            "settings": {
                "chromium_flags": D3D11_GPU_FLAGS,
                "ffmpeg_encoder": "h264_qsv",
                "ffmpeg_args": ["-c:v", "h264_qsv", "-global_quality", "20", "-look_ahead", "1", "-pix_fmt", "nv12"],
                "frame_transport": "ram_pipe",
                "whisper_quantization": "int8",
                "whisper_cpu_threads": 6,
                "shadows_mode": "high_pcf_soft",
                "lightweight_shadows": False,
            },
        }

    if hw_webgl and is_nvidia and encoders.get("h264_nvenc") and ram_gb >= 8.0:
        return {
            "profile": "NVIDIA_GPU",
            "reason": "GPU NVIDIA con WebGL hardware y codificador FFmpeg h264_nvenc operativo.",
            "settings": {
                "chromium_flags": D3D11_GPU_FLAGS,
                "ffmpeg_encoder": "h264_nvenc",
                "ffmpeg_args": ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "20", "-pix_fmt", "nv12"],
                "frame_transport": "ram_pipe",
                "whisper_quantization": "int8",
                "whisper_cpu_threads": min(6, max(2, threads // 2)),
                "shadows_mode": "high_pcf_soft",
                "lightweight_shadows": False,
            },
        }

    if hw_webgl and is_amd and encoders.get("h264_amf") and ram_gb >= 8.0:
        return {
            "profile": "AMD_GPU",
            "reason": "GPU AMD/Radeon con WebGL hardware y codificador FFmpeg h264_amf operativo.",
            "settings": {
                "chromium_flags": D3D11_GPU_FLAGS,
                "ffmpeg_encoder": "h264_amf",
                "ffmpeg_args": ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20", "-pix_fmt", "nv12"],
                "frame_transport": "ram_pipe",
                "whisper_quantization": "int8",
                "whisper_cpu_threads": min(6, max(2, threads // 2)),
                "shadows_mode": "standard",
                "lightweight_shadows": False,
            },
        }

    compat_threads = min(4, max(1, threads // 2))
    return {
        "profile": "COMPATIBILITY_CPU",
        "reason": "Modo seguro para equipos sin aceleración GPU/encoder completa o con RAM limitada (< 12 GB).",
        "settings": {
            "chromium_flags": D3D11_GPU_FLAGS if hw_webgl else GL_COMPAT_FLAGS,
            "ffmpeg_encoder": "libx264",
            "ffmpeg_args": ["-c:v", "libx264", "-preset", "fast", "-crf", "21", "-pix_fmt", "yuv420p"],
            "frame_transport": "ram_pipe" if ram_gb >= 6.0 else "disk_fallback",
            "whisper_quantization": "int8",
            "whisper_cpu_threads": compat_threads,
            "shadows_mode": "lightweight",
            "lightweight_shadows": True,
        },
    }


def detect_hardware_profile(save_path: Path | None = DEFAULT_PROFILE_PATH) -> dict[str, Any]:
    """Run full hardware probe, select optimal profile, and optionally persist JSON report."""
    cpu_info = detect_cpu_info()
    ram_gb = detect_ram_gb()
    encoders = probe_ffmpeg_encoders()
    gpu_info = probe_webgl_gpu()
    decision = select_hardware_profile(cpu_info, ram_gb, gpu_info, encoders)

    report: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "profile": decision["profile"],
        "reason": decision["reason"],
        "hardware": {
            "cpu": cpu_info,
            "ram_gb": ram_gb,
            "webgl_gpu": gpu_info,
            "ffmpeg_encoders": encoders,
        },
        "settings": decision["settings"],
    }

    if save_path is not None:
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    return report


def print_report(report: dict[str, Any], saved_path: Path | None) -> None:
    hw = report["hardware"]
    cpu = hw["cpu"]
    gpu = hw["webgl_gpu"]
    enc = hw["ffmpeg_encoders"]
    cfg = report["settings"]

    active_encoders = [k for k, v in enc.items() if v]
    print("====================================================================")
    print(f"  HARDWARE CHECKER — PERFIL ASIGNADO: {report['profile']}")
    print("====================================================================")
    print(f"  CPU        : {cpu['name']} ({cpu['logical_threads']} hilos lógicos)")
    print(f"  RAM        : {hw['ram_gb']:.2f} GB")
    print(f"  WebGL GPU  : {gpu['renderer'] or '(no detectada)'} | HW={gpu['is_hardware']}")
    print(f"  FFmpeg Enc : {', '.join(active_encoders) if active_encoders else 'ninguno'}")
    print("--------------------------------------------------------------------")
    print(f"  Motivo     : {report['reason']}")
    print(f"  Video Enc  : {cfg['ffmpeg_encoder']} ({' '.join(cfg['ffmpeg_args'])})")
    print(f"  Transporte : {cfg['frame_transport']}")
    print(f"  Whisper    : {cfg['whisper_quantization']} | {cfg['whisper_cpu_threads']} hilos")
    print(f"  Sombras 3D : {cfg['shadows_mode']} (lightweight={cfg['lightweight_shadows']})")
    if saved_path is not None:
        print(f"  Diagnóstico: {saved_path}")
    print("====================================================================")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verificador independiente de hardware para asignar el perfil óptimo de renderizado."
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_PROFILE_PATH, help="Ruta JSON de salida.")
    parser.add_argument("--no-save", action="store_true", help="No escribir temp/hardware_profile.json.")
    parser.add_argument("--json", action="store_true", help="Imprimir diagnóstico completo en JSON.")
    parser.add_argument("--check", action="store_true", help="Verifica los 4 perfiles y el equipo actual.")
    return parser.parse_args()


def _run_self_tests() -> None:
    assert select_hardware_profile(
        {"name": "Ultra 7", "logical_threads": 22}, 16.0,
        {"is_hardware": True, "vendor": "Intel", "renderer": "ANGLE (Intel, Intel(R) Arc(TM) Graphics, D3D11)"},
        {"h264_qsv": True, "h264_nvenc": False, "h264_amf": False, "libx264": True},
    )["profile"] == "ULTRA_INTEL_ARC"
    assert select_hardware_profile(
        {"name": "Ryzen 7", "logical_threads": 16}, 16.0,
        {"is_hardware": True, "vendor": "NVIDIA", "renderer": "ANGLE (NVIDIA GeForce RTX 4060 Direct3D11)"},
        {"h264_qsv": False, "h264_nvenc": True, "h264_amf": False, "libx264": True},
    )["profile"] == "NVIDIA_GPU"
    assert select_hardware_profile(
        {"name": "Ryzen 5", "logical_threads": 12}, 16.0,
        {"is_hardware": True, "vendor": "AMD", "renderer": "ANGLE (AMD Radeon RX 6700 XT Direct3D11)"},
        {"h264_qsv": False, "h264_nvenc": False, "h264_amf": True, "libx264": True},
    )["profile"] == "AMD_GPU"
    assert select_hardware_profile(
        {"name": "Office", "logical_threads": 8}, 8.0,
        {"is_hardware": False, "vendor": "Google", "renderer": "Google SwiftShader"},
        {"h264_qsv": False, "h264_nvenc": False, "h264_amf": False, "libx264": True},
    )["profile"] == "COMPATIBILITY_CPU"


def main() -> int:
    args = parse_args()
    if args.check:
        _run_self_tests()
    save_path = None if args.no_save else args.output.resolve()
    report = detect_hardware_profile(save_path=save_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report, save_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
