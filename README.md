# Bento HUD Short Engine — Edición LITE (GitHub / Portafolio)

Motor local 100% offline-first para generar **YouTube Shorts / Reels / TikTok (1080x1920 @ 60 fps)** a partir de guiones JSON usando Three.js, GSAP, Edge-TTS, Whisper cuantizado (`int8`) y FFmpeg con detección automática de hardware.

---

## Arquitectura Técnica

1. **`scripts/hardware_checker.py`:** Detecta CPU, RAM física, renderer WebGL real en Chromium headless y encoders disponibles en FFmpeg (`h264_qsv`, `h264_nvenc`, `h264_amf` o respaldo seguro `libx264`). Guarda el perfil óptimo en `temp/hardware_profile.json`.
2. **`scripts/render_video.py`:**
   - Sintetiza locución con `edge-tts`.
   - Extrae timestamps por palabra con `openai-whisper` (`base`, cuantización `int8`).
   - Captura frames deterministas en memoria desde Chromium y los canaliza directo por `stdin` hacia `ffmpeg` (`RAM Pipe`).
3. **`plantillas/hud_short.html`:** Interfaz HUD 32-Bit + Three.js con paleta cian fija (`#00F5D4`) y 2 primitivas geométricas básicas (`cubo` y `placa`).

---

## Instalación Rápida

### Requisitos previos del sistema (Windows)

Antes de ejecutar `pip install -r requirements.txt`, asegúrate de contar con lo siguiente en tu equipo:

1. **Python 3.10 o superior:** durante la instalación en Windows marca la casilla **"Add Python to PATH"** (verifica con `python --version`).
2. **FFmpeg instalado en el sistema y agregado al PATH de Windows:** puedes instalarlo rápidamente desde PowerShell o CMD con:
   ```powershell
   winget install Gyan.FFmpeg
   ```
   Reinicia la terminal y verifica que responda correctamente con:
   ```powershell
   ffmpeg -version
   ```
3. **Navegador Chromium de Playwright:** se descarga tras instalar las librerías Python ejecutando `playwright install chromium`.
4. **Conexión a internet activa:** requerida **únicamente** para la síntesis de voz neuronal gratuita de **Edge-TTS**; el renderizado 3D, la transcripción con **Whisper** y la codificación con **FFmpeg** corren **100% en local**.

### Instalación de dependencias Python

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
playwright install chromium
```

### Verificar hardware y entorno

```bash
python scripts/hardware_checker.py
python scripts/render_video.py --check
```

---

## Personalización y Uso

1. Abre `config.json` y coloca únicamente el arroba de tu canal:

```json
{
  "handle": "@tu_canal"
}
```

2. Renderiza el guion de demostración (`ejemplo_short.json`):

```bash
python scripts/render_video.py ejemplo_short.json --output output/demo_lite.mp4
```

---

## Comparativa: Edición LITE vs. Edición PRO

| Característica | Edición LITE (Gratuita) | Edición PRO (~25 USD) |
| --- | --- | --- |
| Resolución y FPS | Short `1080x1920` a `60 fps` | Short `1080x1920` + YouTube Largo `1920x1080` (`60 fps`) |
| Duración máxima por video | **30 segundos** | Ilimitada (capítulos modulares + `concat`) |
| Paleta visual | Cian fija (`#00F5D4`) | **5 paletas dinámicas** (`lerp 0.6s`) + remate ámbar `#FFB703` |
| Modelos 3D | 2 primitivas básicas (`cubo`, `placa`) | `chip_die`, `gpu_core`, `wafer`, `transistor_gate`, `ram_stick`, `server_rack`, `pcb_board`, `retro_crt` y más |
| Personajes & VFX | No | Personajes **Chibi-Voxel 3D**, mascotas rítmicas, `handSocket`, explosiones y *camera shake* |
| Temáticas avanzadas | Genérica | Hardware, baterías, química, física, ingeniería civil, derecho, historia, economía |
| Insumos & Brand Kit | Solo `handle` | `doc_parser.py` (`.pdf/.docx/.xlsx/OCR`) + White-Label completo |

---

## Licencia

Este proyecto (Edición LITE) se distribuye bajo la **Licencia MIT**. Consulta el archivo [LICENSE](LICENSE) para conocer los términos completos.

## ⚡ Edición Pro — Comercial & White-Label ($14.99 USD Lanzamiento)

Desbloquea la versión completa sin límite de duración (`9:16` Shorts y `16:9` YouTube Largo), catálogo 3D procedural avanzado, personajes **Chibi-Voxel 3D**, animaciones de desarme (*exploded views*), extracción documental con OCR (`doc_parser.py`) y personalización **White-Label** total con licencia de uso comercial ilimitado.

[![Obtener Edición Pro en Ko-fi](https://img.shields.io/badge/Comprar_Edición_Pro-Ko--fi_($14.99_USD_·_Primeras_15_copias)-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/s/436bd1815b)

> **Descarga instantánea:** Oferta de lanzamiento limitada a las primeras **15 compras** (precio regular `$24.99 USD`). El pago mediante Ko-fi (PayPal o tarjeta internacional) libera automáticamente el paquete completo `VideoEngine3D_Pro_v1.0.zip`.

<details>
<summary>🇪🇨 <b>¿Estás en Ecuador? Ver opción de pago local por transferencia (sin comisiones)</b></summary>
<br>

Si prefieres pagar mediante transferencia bancaria directa dentro de Ecuador (**Banco Pichincha**, **Banco Guayaquil** o **Banco del Pacífico**):

1. Escribe al correo **`carnesincarne2@gmail.com`** con el asunto `Compra Video Engine 3D Pro`.
2. Indica el banco de tu preferencia para recibir los datos de transferencia.
3. Una vez enviado el comprobante, recibirás el enlace privado de descarga directa en menos de 24 horas.

</details>
