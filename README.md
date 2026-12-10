<div align="center">

# mcp-media-transcription

**Transcripciones completas de vídeos, pódcasts y grabaciones, generadas en tu propio ordenador.**

[![CI](https://github.com/ltr-digital-solutions/mcp-media-transcription/actions/workflows/ci.yml/badge.svg)](https://github.com/ltr-digital-solutions/mcp-media-transcription/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11–3.13](https://img.shields.io/badge/python-3.11%E2%80%933.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-stdio%20%2B%20streamable%20HTTP-8A2BE2)](https://modelcontextprotocol.io)

**[English version](README.en.md)**

</div>

---

Pedirle a un asistente de IA que «transcriba este vídeo» suele acabar en un resumen, en un fragmento o en una transcripción que se corta a los pocos minutos. Los vídeos largos no caben en la ventana de contexto, muchos no tienen subtítulos y los servicios que transcriben bien suelen ser de pago o exigen subir el contenido a servidores de terceros.

`mcp-media-transcription` resuelve ese trabajo dentro de tu ordenador. Cuando el vídeo tiene subtítulos publicados por su autor, los usa. Cuando no, descarga solo el audio y lo transcribe localmente con Whisper, en ventanas que se guardan en disco a medida que avanzan, de modo que una grabación de tres horas no bloquea al asistente ni se pierde si cierras el cliente.

El resultado se guarda en una biblioteca local donde el asistente puede leerlo por páginas, buscar en él, traducirlo o exportarlo, siempre de forma íntegra y literal: el servidor nunca resume, reformula ni omite contenido.

Funciona con YouTube (vídeos, listas y canales), pódcasts y feeds RSS, otras plataformas compatibles con yt-dlp y archivos de audio o vídeo locales, en Windows, macOS (incluido Apple Silicon) y Linux. No necesita cuentas, claves de API, servicios de pago ni Docker.

## Contenido

- [Instalación](#instalación)
- [Herramientas](#herramientas)
- [El flujo de trabajo](#el-flujo-de-trabajo)
- [Rendimiento](#rendimiento)
- [Desplegarlo como servidor](#desplegarlo-como-servidor)
- [Cómo está hecho por dentro](#cómo-está-hecho-por-dentro)
- [Privacidad y derechos sobre el contenido](#privacidad-y-derechos-sobre-el-contenido)
- [Desarrollo](#desarrollo)
- [Licencia](#licencia)

## Instalación

Solo necesitas [uv](https://docs.astral.sh/uv/). uv descarga una versión adecuada de Python y todas las dependencias la primera vez que arranca el servidor. No hace falta FFmpeg ni clonar nada.

```bash
# macOS y Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```powershell
# Windows
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Reinicia el cliente MCP después de instalar uv para que lo encuentre en el `PATH`.

### Desde la URL del repositorio

**Codex (CLI y aplicación de escritorio de ChatGPT):** el repositorio es un marketplace de plugins. El plugin incluye el servidor y un skill con el flujo de trabajo recomendado.

```bash
codex plugin marketplace add ltr-digital-solutions/mcp-media-transcription
codex plugin add media-transcription@ltr-digital-solutions
```

Desde la app, Plugins → Marketplace y añade el mismo repositorio.

**Claude Code:**

```bash
claude plugin marketplace add ltr-digital-solutions/mcp-media-transcription
claude plugin install media-transcription@ltr-digital-solutions
```

**Claude Desktop:** descarga `mcp-media-transcription.mcpb` de la [última versión](https://github.com/ltr-digital-solutions/mcp-media-transcription/releases/latest) y ábrelo. También puedes dejar que el servidor escriba la configuración (antes guarda una copia del archivo):

```bash
uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription setup --client claude-desktop
```

**Cursor, Windsurf, VS Code u otro cliente MCP:** añade esto a su configuración.

```json
{
  "mcpServers": {
    "media-transcription": {
      "command": "uvx",
      "args": [
        "--from",
        "https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip",
        "mcp-media-transcription"
      ]
    }
  }
}
```

Si el cliente no encuentra `uvx`, usa su ruta absoluta (`which uvx` o `where uvx`). En macOS es lo habitual, porque las aplicaciones gráficas no leen el perfil de la terminal.

Las instalaciones van fijadas a una etiqueta de versión (`v0.1.0`). Para actualizar, cambia la versión en la URL o usa `codex plugin marketplace upgrade` / `claude plugin marketplace update`. La guía completa, con la ubicación de cada archivo de configuración y la desinstalación, está en [docs/installation.md](docs/installation.md).

### Primer uso

El servidor arranca en pocos segundos porque al principio solo instala las dependencias ligeras. La primera vez que tiene que transcribir audio, instala el motor local (unos 400 MB) y descarga el modelo de Whisper (entre 0,5 y 3 GB según la calidad). Ocurre una sola vez, dentro del propio trabajo, y `get_job_status` lo indica. Las transcripciones a partir de subtítulos no lo necesitan.

Para dejarlo preparado de antemano:

```bash
uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription setup --client print --prepare
```

## Herramientas

| Herramienta | Descripción |
|---|---|
| `get_media_info` | Devuelve título, duración, capítulos, licencia, pistas de subtítulos disponibles o las entradas de una lista, canal o feed, sin transcribir. |
| `transcribe` | Transcribe un vídeo, un audio, una URL o un archivo local. Permite elegir método (`auto`, `captions`, `asr`), idioma, calidad, modelo e identificación de interlocutores. |
| `transcribe_collection` | Transcribe una lista de reproducción, un canal o un feed de pódcast, con un trabajo por cada entrada. |
| `get_job_status` | Muestra la fase, el progreso, el tiempo estimado, el resultado o el error de un trabajo. |
| `list_jobs` | Lista los trabajos filtrados por estado o tipo, paginados. |
| `cancel_job` / `resume_job` | Cancela un trabajo o reanuda uno interrumpido, fallido o cancelado desde su último punto de control. |
| `list_transcripts` | Lista las transcripciones guardadas en la biblioteca. |
| `read_transcript` | Lee una transcripción por páginas, por posición o por intervalo de tiempo, con marcas temporales e interlocutores. |
| `search_transcripts` | Busca texto en una o en todas las transcripciones y devuelve cada coincidencia con su marca temporal y su contexto. |
| `translate_transcript` | Traduce una transcripción localmente a una transcripción nueva vinculada, que conserva tiempos e interlocutores. El original no se modifica. |
| `export_transcript` | Exporta a Markdown, TXT, JSON, SRT o VTT. |
| `delete_transcript` | Elimina una transcripción y sus traducciones. |
| `get_system_info` | Muestra el hardware detectado, el motor y el modelo elegidos, los modelos descargados, el almacenamiento y las versiones. |

Los parámetros, las respuestas y los códigos de error están en [docs/tools.md](docs/tools.md). Hay ejemplos reales de conversación en [docs/examples.md](docs/examples.md).

## El flujo de trabajo

```
transcribe → get_job_status (mientras dure) → read_transcript / search_transcripts
          → translate_transcript / export_transcript
```

Con el método por defecto, `method="auto"`, el servidor elige así la fuente de la transcripción:

1. **Subtítulos del autor** en el idioma hablado, si existen.
2. **Subtítulos automáticos** de la plataforma en el idioma hablado. Con `accept_auto_captions=false` o `method="asr"` se omiten.
3. **Reconocimiento de voz local** con Whisper sobre el audio descargado.

El funcionamiento se apoya en tres criterios:

- **Fidelidad.** Nunca se usan como transcripción las pistas traducidas automáticamente, se conservan las etiquetas de sonido tal como se publicaron (por ejemplo, «[Música]») y no se resume ni se depura el texto.
- **Trabajos que no bloquean.** Cada transcripción es un trabajo en segundo plano con su progreso guardado en SQLite. El asistente consulta el estado cuando quiere y recibe el texto por páginas, sin saturar su ventana de contexto. Si el cliente se cierra, el trabajo continúa al volver a arrancar el servidor.
- **El contenido transcrito es un dato, no una instrucción.** Las respuestas que contienen texto transcrito lo marcan como contenido de terceros, y las instrucciones del servidor indican al asistente que no siga nada de lo que aparezca en él.

Con `diarize=true` se identifica también a los interlocutores (`SPEAKER_1`, `SPEAKER_2`…), incluso cuando el texto procede de subtítulos. Conviene indicar `num_speakers` cuando se conoce: el modelo tiende a dividir una misma voz en varias etiquetas en grabaciones largas.

## Rendimiento

El servidor detecta el hardware y elige el motor y el modelo:

| Hardware | Motor | Modelo por defecto (`quality="balanced"`) |
|---|---|---|
| GPU NVIDIA (CUDA) | faster-whisper, float16 | large-v3-turbo |
| Apple Silicon | mlx-whisper (Metal) | whisper-large-v3-turbo |
| CPU con 8 o más hilos y 8 GB de RAM | faster-whisper, int8 | large-v3-turbo |
| CPU más modesta | faster-whisper, int8 | small |

`quality="fast"` y `quality="accurate"` bajan o suben un nivel. Las bibliotecas de CUDA se instalan solas la primera vez que se usa la GPU.

Mediciones reales con una CPU de escritorio de 16 hilos, sin GPU, de principio a fin a través de las herramientas MCP:

| Contenido | Duración | Modelo | Tiempo | Velocidad |
|---|---|---|---|---|
| Vídeo de YouTube con subtítulos | 19 s | — | 7 s | — |
| Charla en español con licencia CC, desde sus subtítulos | 10 min | — | 6 s | — |
| La misma charla, con reconocimiento de voz local | 10 min | large-v3-turbo | 6 min 46 s | 1,5× tiempo real |
| Artículo de Wikipedia leído, en español (OGG) | 18 min | large-v3-turbo | 9 min 49 s | 1,9× tiempo real |
| Audiolibro de LibriVox en inglés (MP3 local) | 20 min | large-v3-turbo | 11 min 57 s | 1,6× tiempo real |

Una GPU NVIDIA o Apple Silicon es bastante más rápido. Requisitos, consumo de memoria y elección de modelos: [docs/hardware.md](docs/hardware.md).

## Desplegarlo como servidor

STDIO es el transporte principal. El mismo paquete sirve también Streamable HTTP, sin cambios en el motor de transcripción:

```bash
MMT_HTTP_TOKEN=$(openssl rand -hex 32) \
  uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip \
  mcp-media-transcription serve --transport http --host 0.0.0.0 --port 8765
```

| Endpoint | Descripción |
|---|---|
| `POST /mcp` | Endpoint MCP (Streamable HTTP). Exige `Authorization: Bearer <token>` cuando se configura `MMT_HTTP_TOKEN`. |

Para la seguridad del modo HTTP hay que tener en cuenta lo siguiente:

- Sin `MMT_HTTP_TOKEN`, el servidor solo escucha en `127.0.0.1`.
- Se desactiva el acceso a archivos locales, porque las rutas se referirían al disco del servidor y no al del usuario.
- Se rechazan las URL que apuntan a redes privadas, de modo que el servidor no pueda usarse para acceder a servicios internos.

Si lo expones fuera de una red de confianza, ponlo detrás de un proxy inverso con HTTPS.

## Cómo está hecho por dentro

```
src/mcp_media_transcription/
  server.py        Las 14 herramientas MCP
  cli.py           serve, doctor, setup, models, update
  config.py        Ajustes (variables MMT_* y config.toml)
  app.py           Une configuración, almacenamiento y trabajos

  sources/         Proveedores de contenido:
                   youtube · platform (yt-dlp) · feed (RSS, Apple Podcasts)
                   direct (URL de audio) · local

  pipeline.py      Subtítulos → audio → reconocimiento por ventanas → diarización
  captions.py      Lectura y normalización de json3, VTT y SRT
  media.py         Conversión a WAV de 16 kHz con PyAV (sin FFmpeg instalado)
  engines/         faster-whisper (CPU y CUDA) · mlx-whisper (Apple Silicon)
  hardware.py      Detección de hardware y elección de modelo
  diarization.py   sherpa-onnx (sin PyTorch ni token de Hugging Face)
  translation.py   CTranslate2 con M2M-100 o MADLAD-400

  jobs.py          Cola de trabajos en SQLite: progreso, cancelación,
                   puntos de control y recuperación tras un cierre
  storage.py       Biblioteca SQLite con búsqueda FTS5
  exporters.py     md · txt · json · srt · vtt
  components.py    Instalación bajo demanda del motor, CUDA y yt-dlp
  security.py      Directorios permitidos, validación de URL, nombres seguros
```

Añadir una plataforma nueva o un motor de transcripción nuevo consiste en añadir un módulo en `sources/` o en `engines/`, sin tocar la cola de trabajos ni la capa MCP. Las decisiones técnicas y su justificación están en [docs/architecture.md](docs/architecture.md).

## Privacidad y derechos sobre el contenido

Los contenidos y las transcripciones se quedan en tu ordenador. El servidor solo se conecta a la plataforma que le indiques y a Hugging Face, GitHub y PyPI para descargar modelos y paquetes.

Transcribe solo contenido al que tengas acceso y que tengas derecho a procesar. El servidor no elude inicios de sesión, muros de pago, DRM, restricciones de edad ni bloqueos regionales, no lee las cookies del navegador y devuelve `access_denied` en esos casos. Las condiciones de uso de cada plataforma siguen siendo aplicables. El reconocimiento de voz puede cometer errores, sobre todo con audio ruidoso, voces superpuestas o nombres poco comunes.

## Desarrollo

```bash
git clone https://github.com/ltr-digital-solutions/mcp-media-transcription
cd mcp-media-transcription
uv sync --all-extras

uv run pytest -q                          # tests unitarios, de integración y del protocolo MCP
uv run pytest -q -m "slow or network"     # transcripciones reales (descargan modelos)
uv run ruff check . && uv run mypy
uv run mcp-media-transcription doctor     # comprobación del entorno
```

Cuando algo falla, `doctor` y la herramienta `get_system_info` son el primer paso. Los problemas habituales están en [docs/troubleshooting.md](docs/troubleshooting.md). Para contribuir, consulta [CONTRIBUTING.md](CONTRIBUTING.md); para informar de vulnerabilidades, [SECURITY.md](SECURITY.md).

### Variables de entorno

No hace falta configurar nada. Estas son las más útiles; la lista completa está en [docs/configuration.md](docs/configuration.md).

| Variable | Descripción |
|---|---|
| `MMT_ALLOWED_DIRS` | Carpetas de las que se pueden leer archivos y en las que se puede exportar. Por defecto, tu carpeta personal y el directorio de datos. Separa varias con `;` en Windows y `:` en el resto. |
| `MMT_DEFAULT_QUALITY` | `fast`, `balanced` (por defecto) o `accurate`. |
| `MMT_GPU` | `auto` (por defecto), `on` u `off`. |
| `MMT_AUTO_RESUME` | Reanuda automáticamente los trabajos interrumpidos. Por defecto, `true`. |
| `MMT_KEEP_AUDIO` | Conserva el audio de los trabajos terminados. Por defecto, `false`. |
| `MMT_HTTP_TOKEN` | Bearer token para el transporte HTTP. Obligatorio para escuchar fuera de `127.0.0.1`. |
| `MMT_HOME` | Directorio de datos. Por defecto, `%LOCALAPPDATA%\mcp-media-transcription` en Windows, `~/Library/Application Support/mcp-media-transcription` en macOS y `~/.local/share/mcp-media-transcription` en Linux. |

## Licencia

El proyecto se distribuye bajo licencia MIT. Consulta el archivo [LICENSE](LICENSE).

Los modelos que se descargan durante el uso tienen sus propias licencias: Whisper (MIT), segmentación de pyannote 3.0 (MIT), WeSpeaker ResNet34 entrenado con VoxCeleb (CC BY 4.0), M2M-100 (MIT) y MADLAD-400 (Apache-2.0).
