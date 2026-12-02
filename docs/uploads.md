# Uploads

How call audio gets into ECRXN Dispatch, and how tones and voice that arrive as two clips become one call.

- [The upload address](#the-upload-address) · [Fields](#fields) · [Responses](#responses) · [Examples](#examples)
- [Split uploads (tones first, voice after)](#split-uploads-tones-first-voice-after)

---

## The upload address

`POST http://<server>:9911/api/call-upload` as `multipart/form-data`. Scanner software that uploads
"RDIO-style" (RDIO Scanner downstreams, SDRTrunk, Trunk Recorder) already speaks this format.

Every upload needs the system's **API key** and **System ID** (both on **Radio Systems → General**):

| | Send it as any of |
|---|---|
| API key | header `Authorization: Bearer <key>`, or field `key` |
| System ID | field `system` or `system_id`, or header `X-System-ID` |

The two together pick the system. One API key can serve systems with different System IDs (one downstream sending
several RDIO systems), and several systems can share a System ID with different keys (separate downstreams).
Systems can even share **both**: the call goes to every system whose **Talkgroups** list (General tab) has its
`talkgroup`, or, if none lists it, to every system with no list ([Setup](setup.md#first-steps)). A talkgroup no
system takes gets **404** `talkgroup_not_assigned`. When several systems take a call, the reply's
`result.systems` lists what each did.

## Fields

| Field | |
|---|---|
| `audio` | **Required.** The audio file (MP3, WAV, M4A… anything ffmpeg reads) |
| `talkgroup` | The talkgroup; triggers with a talkgroup only match their own |
| `talkgroupLabel` | Optional talkgroup name, shown as `{talkgroup_name}` (RDIO uploaders send it) |
| `start_time` | When the call started, in seconds since 1970 |
| `dateTime` | Or the start as epoch seconds (what SDRTrunk / RdioScanner send) or UTC ISO-8601, e.g. `2026-11-12T21:01:17Z` |

Without a start time, the time it arrived is used. Other fields are kept with the call.

## Responses

| Status | Meaning |
|---|---|
| **200** | Received. `result.triggers_fired` lists the triggers that fired, `result.merged` says if it was joined to an earlier tones clip |
| **202** | Held by Split Dispatch, waiting for the voice that follows ([split uploads](#split-uploads-tones-first-voice-after)) |
| **400 / 401 / 403 / 404** | System ID missing / API key missing / API key for another system / no such system. The body has `error.code` and a `hint` |
| **422** | The audio couldn't be used (too short, unreadable) |
| **500** | Something failed on the server; see the log |

```json
{ "success": true, "message": "Call imported successfully",
  "result": { "radio_system_id": 1, "merged": false, "triggers_fired": ["Station 4 Fire"] } }
```

## Examples

```bash
curl -X POST http://localhost:9911/api/call-upload \
     -H "Authorization: Bearer YOUR_API_KEY" \
     -F system=6643 -F talkgroup=100 -F audio=@dispatch.mp3
```

Or the included Python uploader, [`upload_example.py`](upload_example.py):

```bash
python docs/upload_example.py --url http://localhost:9911/api/call-upload \
    --system 6643 --token YOUR_API_KEY --audio dispatch.mp3 --talkgroup 100
```

---

## Split uploads (tones first, voice after)

Recorders upload each transmission on its own, so a page keyed up twice (tones, then the dispatcher's voice)
arrives as two uploads. With Split Dispatch off, the tones clip is a call and the voice clip, having no tones, is
thrown away. **Split Dispatch** (on the system's **Upload** tab) joins them:

- Tones with little or no voice after them are **held**.
- The next clip on the same talkgroup with real voice is **joined** to them, however short ("Engine 5 respond";
  even shorter than the minimum length). If that makes a complete call it's sent straight away; if not, it waits
  a few seconds for more voice and is then sent with what it has.
- More tones while only tones are held are **stacked** (Fire and EMS paged back to back, then one voice message):
  one call, both triggers.
- Tones that arrive when the held call already has voice start a **new call**, so two pages aren't run together.
- A clip with no voice in it (a key-up, static, a squelch tail) is ignored and doesn't count as the voice.
- Tones that never get any voice are **dropped**: nothing is saved and no alert is sent.
- The same transmission uploaded again (many recorders send the tones, then the whole call with the tones in it;
  simulcast and second recorders send copies) is recognised by its start time and used once, so the tones aren't
  played twice. A dispatcher really toning twice is kept.
- Uploads on a talkgroup are decided in the order they arrived, so a voice clip that comes in while its tones are
  still being checked waits for them.

Clips are matched on the recorder's start time (`start_time` / `dateTime`) when it sends one, else on when they
arrived. Held calls live in the server's memory, so keep one server process (`WEB_CONCURRENCY=1`, the default).
Each decision is logged as a `[split]` line (held, joined, sent on its own, dropped) with the seconds of speech heard.

| Setting | What it does | Start with |
|---|---|---|
| **Split Dispatch** | On: hold tones and join them to the voice that follows. Off: every upload is its own call | On if tones and voice arrive as separate clips |
| **Voice for a complete call** (s) | Seconds of speech that make a call complete, so it's sent without waiting. Less voice waits a few seconds for more first | 3 |
| **Merge window** (s) | Longest gap from the end of the held audio to the start of the next clip for them to be joined | 15 |

New systems start with these values; **Use recommended settings** on the Upload tab puts them back.

| Problem | Try |
|---|---|
| Unrelated traffic gets joined to a page | A shorter merge window (8–10) |
| The voice isn't joined (the log says the next clip came too late) | A longer merge window (20–30) |
| Alerts wait a few seconds after short messages | Lower **Voice for a complete call** (e.g. 1.5) |
| Tones with voice are dropped as "no voice" | Check the audio isn't very quiet or clipped; the log shows the speech it heard |
