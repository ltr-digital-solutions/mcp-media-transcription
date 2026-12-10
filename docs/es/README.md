# mcp-media-transcription

Servidor MCP que proporciona a los asistentes de IA transcripciones completas
de vídeos de YouTube, listas de reproducción, canales, pódcasts y archivos de
audio o vídeo locales. Todo se ejecuta en tu ordenador: sin cuentas, claves de
API, servicios de pago ni servidores propios.

[English version](../../README.md)

- Usa los subtítulos publicados con el vídeo cuando existen y transcribe el
  audio localmente con Whisper cuando no existen (o cuando pides más
  precisión).
- Admite contenidos de cualquier duración. Los trabajos largos se ejecutan en
  segundo plano, informan del progreso, sobreviven a reinicios y se pueden
  cancelar o reanudar.
- Marcas temporales, detección automática del idioma e identificación
  opcional de interlocutores.
- Búsqueda de texto completo en todo lo transcrito.
- Traducción local que conserva siempre la transcripción original.
- Exportación a Markdown, TXT, JSON, SRT y VTT.
- Funciona con Codex, Claude Desktop, Claude Code, Cursor y cualquier otro
  cliente MCP, en Windows, macOS (incluido Apple Silicon) y Linux.

Las transcripciones son íntegras y literales. El servidor nunca resume,
reformula ni omite contenido; resumir queda en manos de ti y de tu asistente.

## Índice

- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Uso](#uso)
- [Cómo se obtiene la transcripción](#cómo-se-obtiene-la-transcripción)
- [Herramientas MCP](#herramientas-mcp)
- [Hardware y rendimiento](#hardware-y-rendimiento)
- [Configuración](#configuración)
- [Privacidad y derechos sobre el contenido](#privacidad-y-derechos-sobre-el-contenido)
- [Resolución de problemas](#resolución-de-problemas)
- [Desarrollo](#desarrollo)

## Requisitos

Solo necesitas instalar [uv](https://docs.astral.sh/uv/), un gestor de
paquetes de Python. uv descarga una versión adecuada de Python y todas las
dependencias la primera vez que arranca el servidor.

```bash
# macOS y Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```powershell
# Windows
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

También puedes usar `brew install uv` o `winget install astral-sh.uv`.
Reinicia el cliente MCP después para que encuentre `uv` en el `PATH`.

No hace falta FFmpeg: el audio se decodifica con las bibliotecas de FFmpeg
que incluye PyAV.

En esta guía, `<pkg>` es la URL del archivo de la versión publicada:

```
https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip
```

## Instalación

Todos los métodos instalan desde este repositorio de GitHub. No hay que
clonar ni editar nada. La [guía de instalación en inglés](../installation.md)
incluye más detalles, actualizaciones y desinstalación.

### Codex (aplicación de escritorio de ChatGPT, Codex CLI)

El repositorio es un marketplace de plugins. En la aplicación de escritorio,
abre **Plugins**, añade el marketplace
`ltr-digital-solutions/mcp-media-transcription` e instala
**Media Transcription**. Desde una terminal:

```bash
codex plugin marketplace add ltr-digital-solutions/mcp-media-transcription
codex plugin add media-transcription@ltr-digital-solutions
```

El plugin incluye el servidor MCP y una skill que explica a Codex el flujo
de trabajo. Para añadir solo el servidor MCP:

```bash
codex mcp add media-transcription -- uvx --from <pkg> mcp-media-transcription
```

### Claude Code

```bash
claude plugin marketplace add ltr-digital-solutions/mcp-media-transcription
claude plugin install media-transcription@ltr-digital-solutions
```

O solo el servidor MCP:

```bash
claude mcp add --scope user media-transcription -- uvx --from <pkg> mcp-media-transcription
```

### Claude Desktop

Descarga `mcp-media-transcription.mcpb` de la
[última versión](https://github.com/ltr-digital-solutions/mcp-media-transcription/releases/latest)
y ábrelo, o arrástralo a **Configuración → Extensiones**.

También puedes dejar que el servidor escriba la configuración (antes guarda
una copia del archivo existente):

```bash
uvx --from <pkg> mcp-media-transcription setup --client claude-desktop
```

Reinicia Claude Desktop después.

### Cursor, Windsurf, VS Code y otros clientes

Añade este servidor a la configuración MCP del cliente:

```json
{
  "mcpServers": {
    "media-transcription": {
      "command": "uvx",
      "args": ["--from", "<pkg>", "mcp-media-transcription"]
    }
  }
}
```

Si el cliente no encuentra `uvx`, usa su ruta absoluta (`which uvx` o
`where uvx`).

### Primer uso

El servidor arranca en pocos segundos porque al principio solo instala las
dependencias ligeras. La primera vez que necesita transcribir audio, instala
el motor local (unos 400 MB) y descarga el modelo de Whisper (entre 0,5 y
3 GB según la calidad). Ocurre una sola vez, dentro del trabajo, y
`get_job_status` lo indica. Las transcripciones a partir de subtítulos no
los necesitan.

Para hacerlo por adelantado:

```bash
uvx --from <pkg> mcp-media-transcription setup --client print --prepare
```

## Uso

Habla con tu asistente con normalidad. Algunos ejemplos:

> Transcribe completo https://www.youtube.com/watch?v=jNQXAC9IVRw

> Transcribe esta entrevista identificando a los interlocutores y expórtala
> en SRT: C:\Users\yo\Vídeos\entrevista.mp4

> Transcribe los últimos 10 episodios de https://feeds.example.org/podcast.xml
> y dime en cuáles hablan del presupuesto.

> Usa el reconocimiento de voz local en lugar de los subtítulos automáticos
> de YouTube para este vídeo, con calidad accurate.

> Traduce la transcripción tr_abc123 al inglés y exporta las dos versiones en
> Markdown.

Hay más casos, con las llamadas a herramientas que generan, en
[docs/examples.md](../examples.md).

Los trabajos largos siguen ejecutándose mientras haces otras cosas.
Pregunta «¿cómo va la transcripción?» y el asistente consultará
`get_job_status`. Si cierras el cliente, el trabajo continúa desde el último
punto de control la próxima vez que arranque el servidor.

## Cómo se obtiene la transcripción

Con el método por defecto, `method="auto"`:

1. Subtítulos escritos por quien publicó el vídeo en el idioma hablado, si
   existen.
2. Si no, los subtítulos automáticos de la plataforma en el idioma hablado
   (el reconocimiento de voz de YouTube). Con `accept_auto_captions=false` o
   `method="asr"` se omiten.
3. Si no, se descarga el audio (solo la pista de audio) y se transcribe
   localmente con Whisper, en ventanas de diez minutos que se guardan en
   disco a medida que avanzan.

Nunca se usan como transcripción las pistas de subtítulos traducidas
automáticamente. Con `diarize=true` también se analiza el audio para
identificar a los interlocutores, incluso cuando el texto procede de
subtítulos. Los archivos locales siempre se transcriben a partir del audio,
salvo que pidas sus archivos de subtítulos adjuntos con `method="captions"`.

## Herramientas MCP

| Herramienta | Función |
| --- | --- |
| `get_media_info` | Título, duración, capítulos, pistas de subtítulos o entradas de una lista o feed, sin transcribir |
| `transcribe` | Transcribe un vídeo, audio, URL o archivo local |
| `transcribe_collection` | Transcribe una lista de reproducción, un canal o un feed de pódcast |
| `get_job_status`, `list_jobs` | Progreso, tiempo estimado, resultados y errores |
| `cancel_job`, `resume_job` | Detiene un trabajo o continúa uno interrumpido, fallido o cancelado |
| `list_transcripts`, `read_transcript` | Explora la biblioteca y lee transcripciones por páginas |
| `search_transcripts` | Encuentra dónde se dijo algo, con marcas temporales |
| `translate_transcript` | Traduce localmente a una transcripción nueva y vinculada |
| `export_transcript` | Escribe archivos Markdown, TXT, JSON, SRT o VTT |
| `delete_transcript` | Elimina una transcripción y sus traducciones |
| `get_system_info` | Hardware, motores, modelos, almacenamiento y versiones |

Parámetros, respuestas y códigos de error: [docs/tools.md](../tools.md)
(en inglés).

## Hardware y rendimiento

El servidor detecta el hardware y elige motor y modelo:

| Hardware | Motor | Modelo por defecto (`quality="balanced"`) |
| --- | --- | --- |
| GPU NVIDIA (CUDA) | faster-whisper, float16 | large-v3-turbo |
| Apple Silicon | mlx-whisper (Metal) | whisper-large-v3-turbo |
| CPU con 8 o más hilos y 8 GB de RAM o más | faster-whisper, int8 | large-v3-turbo |
| CPU más modesta | faster-whisper, int8 | small |

`quality="fast"` y `"accurate"` bajan o suben un nivel. En una CPU de
escritorio de 16 hilos, `large-v3-turbo` transcribió grabaciones de 10 a 28
minutos a 1,5–1,9 veces el tiempo real (unos 35 minutos por hora de audio) y
`small`, a unas 3,4 veces. Una GPU o Apple Silicon es mucho más
rápido. Las bibliotecas de CUDA se instalan solas la primera vez que se usa
la GPU.

Requisitos, mediciones y elección de modelos:
[docs/hardware.md](../hardware.md) (en inglés).

## Configuración

No hace falta configurar nada. Para cambiar los valores por defecto, define
variables de entorno en la entrada del servidor de tu cliente o crea
`config.toml` en el directorio de datos.

| Variable | Valor por defecto | Para qué sirve |
| --- | --- | --- |
| `MMT_ALLOWED_DIRS` | tu carpeta personal y el directorio de datos | Carpetas de las que se pueden leer archivos y en las que se puede exportar. Separa varias con `;` en Windows y `:` en el resto |
| `MMT_DEFAULT_QUALITY` | `balanced` | `fast`, `balanced` o `accurate` |
| `MMT_GPU` | `auto` | `auto`, `on` u `off` |
| `MMT_AUTO_RESUME` | `true` | Reanudar automáticamente los trabajos interrumpidos |
| `MMT_KEEP_AUDIO` | `false` | Conservar el audio de los trabajos terminados |
| `MMT_HOME` | ver abajo | Directorio de datos |

Los datos se guardan en `%LOCALAPPDATA%\mcp-media-transcription` (Windows),
`~/Library/Application Support/mcp-media-transcription` (macOS) o
`~/.local/share/mcp-media-transcription` (Linux). Todas las opciones, el
transporte HTTP para despliegues remotos y la estructura de datos están en
[docs/configuration.md](../configuration.md) (en inglés).

Ejemplo de `config.toml`:

```toml
allowed_dirs = ["D:/Grabaciones", "C:/Users/yo/Vídeos"]
default_quality = "accurate"
```

### Despliegue remoto (Streamable HTTP)

```bash
MMT_HTTP_TOKEN=cambia-esto uvx --from <pkg> mcp-media-transcription serve --transport http --host 0.0.0.0 --port 8765
```

El punto de acceso es `http://<host>:8765/mcp` y los clientes deben enviar
`Authorization: Bearer <token>`. Sin `MMT_HTTP_TOKEN` el servidor solo
escucha en `127.0.0.1`. En modo HTTP se desactiva el acceso a archivos
locales y se rechazan las URL que apuntan a redes privadas.

## Privacidad y derechos sobre el contenido

Los contenidos y las transcripciones se quedan en tu ordenador. El servidor
solo se conecta a la plataforma que indiques y a Hugging Face, GitHub y PyPI
para descargar modelos y paquetes.

Transcribe solo contenido al que tengas acceso y que tengas derecho a
procesar. El servidor no elude inicios de sesión, muros de pago, DRM,
restricciones de edad ni bloqueos regionales, no lee las cookies del
navegador y devuelve `access_denied` en esos casos. Las condiciones de uso
de cada plataforma siguen siendo aplicables; algunas restringen las
descargas automatizadas. El reconocimiento de voz puede cometer errores,
sobre todo con audio ruidoso, voces superpuestas o nombres poco comunes.

## Resolución de problemas

Ejecuta primero la comprobación integrada:

```bash
uvx --from <pkg> mcp-media-transcription doctor
```

| Síntoma | Solución |
| --- | --- |
| El cliente no encuentra `uv` o `uvx` | Instala uv y reinicia el cliente. En macOS, las aplicaciones gráficas no leen el perfil de la terminal: usa la ruta absoluta (`which uvx`) |
| Tiempo de espera agotado en el primer arranque | Ejecuta una vez `uvx --from <pkg> mcp-media-transcription --version` en una terminal y reinicia el cliente |
| `download_failed` con «not a bot» | YouTube está limitando tu red. Espera o usa otra conexión; los subtítulos suelen seguir funcionando con `method="captions"` |
| `access_denied` | Contenido privado, para miembros, con restricción de edad o región, o que exige iniciar sesión. El servidor no lo elude |
| Fallan todas las descargas de repente | Hace falta una versión nueva de yt-dlp. Se actualiza sola tras un fallo (una vez al día); para forzarlo, `mcp-media-transcription update` |
| Archivo local fuera de los directorios permitidos | Añade la carpeta o unidad a `MMT_ALLOWED_DIRS` |
| Es lento | Revisa el plan en `get_system_info`; usa `quality="fast"` para borradores o una GPU |
| Idioma equivocado | Indica `language="es"` (o el código correcto); `language="multi"` si se alternan idiomas |
| El trabajo se interrumpió | Se reanuda al volver a arrancar el servidor; con `MMT_AUTO_RESUME=false`, usa `resume_job` |

Más casos en [docs/troubleshooting.md](../troubleshooting.md) (en inglés).
El registro del servidor está en `logs/server.log`, dentro del directorio de
datos.

## Desarrollo

```bash
git clone https://github.com/ltr-digital-solutions/mcp-media-transcription
cd mcp-media-transcription
uv sync --all-extras
uv run pytest -q
```

Consulta [CONTRIBUTING.md](../../CONTRIBUTING.md) y la
[arquitectura](../architecture.md). Problemas de seguridad:
[SECURITY.md](../../SECURITY.md).

## Licencia

[MIT](../../LICENSE) © LTR Digital Solutions.

Los modelos que se descargan durante el uso tienen sus propias licencias:
Whisper (MIT), segmentación de pyannote 3.0 (MIT), WeSpeaker ResNet34
entrenado con VoxCeleb (CC BY 4.0), M2M-100 (MIT) y MADLAD-400 (Apache-2.0).
