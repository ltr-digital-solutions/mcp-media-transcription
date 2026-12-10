# Examples

Sources, timings and counts come from the v0.1.0 validation runs (Windows 11,
CPU only). The tool calls are what an assistant sends; responses are
shortened, and responses marked as illustrative show the shape, not a
recorded value.

## A YouTube video with published captions

> Transcribe https://www.youtube.com/watch?v=jNQXAC9IVRw in full.

```json
{"tool": "transcribe", "arguments": {"source": "https://www.youtube.com/watch?v=jNQXAC9IVRw"}}
```

The job finishes within the default 20-second wait:

```json
{"status": "completed", "title": "Me at the zoo", "duration_seconds": 19.0,
 "result": {"transcript_id": "tr_Cllyh1SPBc1L", "method": "captions", "language": "en", "cached": false}}
```

```json
{"tool": "read_transcript", "arguments": {"transcript_id": "tr_Cllyh1SPBc1L"}}
```

```
[00:00:01.200] All right, so here we are, in front of the elephants
[00:00:05.318] the cool thing about these guys is that they have really...
[00:00:07.974] really really long trunks
...
```

Asking again for the same video returns the stored transcript immediately
(`"cached": true`).

## Local speech recognition instead of automatic captions

> This Spanish talk only has YouTube's automatic captions. Transcribe it with
> local speech recognition.

```json
{"tool": "transcribe", "arguments": {"source": "https://www.youtube.com/watch?v=hHYQUt98mjg", "method": "asr"}}
```

The call returns while the job is still running. The assistant polls
(illustrative response):

```json
{"tool": "get_job_status", "arguments": {"job_id": "job_..."}}
```

```json
{"status": "running", "stage": "transcribing", "progress": 0.41,
 "processed_seconds": 253.0, "duration_seconds": 618.0, "eta_seconds": 230.0}
```

Result: 519 segments, 1 787 words, language `es` (probability 0.986), model
large-v3-turbo, 6 min 46 s for 10 min 18 s of audio. The same video through
`method="auto"` used its captions and took 6 seconds.

## A long local file

> Transcribe C:\Users\me\Audio\monte-cristo-01.mp3 and export it as Markdown
> and SRT.

```json
{"tool": "transcribe", "arguments": {"source": "C:\Users\me\Audio\monte-cristo-01.mp3"}}
{"tool": "export_transcript", "arguments": {"transcript_id": "tr_...", "format": "md"}}
{"tool": "export_transcript", "arguments": {"transcript_id": "tr_...", "format": "srt"}}
```

```json
{"path": "C:\Users\me\AppData\Local\mcp-media-transcription\exports\the-count-of-monte-cristo-tr_....srt",
 "format": "srt", "bytes": ...}
```

19 min 40 s of audio, 3 189 words, 11 min 57 s on the CPU. If the client is
closed halfway, the job continues from its last ten-minute checkpoint when
the server starts again.

## A podcast feed with speakers

> Transcribe the latest episode of NASA's "Houston We Have a Podcast" and
> label the speakers. There are two hosts and one guest.

```json
{"tool": "transcribe_collection",
 "arguments": {"source": "https://www.nasa.gov/rss/dyn/Houston-We-Have-a-Podcast.rss",
               "limit": 1, "diarize": true, "num_speakers": 3}}
```

The parent job lists one child job per episode, and `read_transcript`
prefixes each line with its speaker label (`SPEAKER_1`, `SPEAKER_2`, ...).
The validation run of this episode (28 minutes) used no `num_speakers` and
the model split the voices into too many labels, which is why the request
above passes it; see [hardware.md](hardware.md#diarization-quality).

## Searching and translating

```json
{"tool": "search_transcripts", "arguments": {"query": "wikipedia"}}
```

Returns each matching segment with its transcript, timestamp and the
neighbouring segments (82 hits in the validation library).

```json
{"tool": "translate_transcript", "arguments": {"transcript_id": "tr_sQu453Ns9mG9", "target_language": "en"}}
```

Creates a new English transcript linked to the Spanish original, with the
same timestamps (50 s for an 18-minute transcript with M2M-100 on the CPU).
The original is not modified.

## Content the server refuses

```json
{"tool": "get_media_info", "arguments": {"source": "https://vimeo.com/1084537"}}
```

```
[access_denied] The platform refused access to https://vimeo.com/1084537
(Content requires login, membership or is geo/DRM restricted; this server does not bypass access controls)
```
