# Human Detection API (FastAPI)

## Image flow

```
Raspberry Pi ──MQTT event (event_id, filenames, counts)──► mqtt_to_influx.py ──► InfluxDB
     │
     └──HTTP POST /api/images/upload (JPGs)──► FastAPI ──► C:\IOT-Server\storage\detections\
                                                  │          ├── original\   annotated\
                                                  │          └── images.db (index + upload state)
                                                  └─background─► S3-compatible cloud bucket
Frontend ◄── /api/detections returns cloud URLs (or PC URL while upload is pending)
```

- **Arrival order doesn't matter.** Images are matched to detection events by filename when
  `/api/detections` is queried.
- **Pi push failed?** If a detection references an image the PC doesn't have, the backend pulls it
  from the Pi's image server (`PI_IMAGE_SERVER`) in the background. This also back-fills older images.
- **Cloud upload failed?** Retried automatically with backoff (30 s, 1 min, 2 min … 1 h).
- **History is kept**: images stay on the PC and in the cloud even after the Pi deletes them.
  Detections without any stored image are hidden by the frontend.

## Environment variables

| Variable | Required | Description |
|---|---|---|
| `INFLUX_URL`, `INFLUX_TOKEN`, `INFLUX_ORG`, `INFLUX_BUCKET` | yes | InfluxDB connection |
| `IMAGE_UPLOAD_API_KEY` | for uploads | Shared secret the Pi sends as `X-API-Key`. Uploads are disabled when unset. |
| `IMAGE_STORAGE_DIR` | no | Default `C:\IOT-Server\storage\detections` |
| `IMAGE_MAX_BYTES` | no | Max size per image, default 10 MB |
| `PI_IMAGE_SERVER` | no | Pi image server for fallback pulls, default `http://10.65.173.157:5000`. Set to empty to disable. |
| `S3_BUCKET` | for cloud | Bucket name. Cloud upload is off when unset. |
| `S3_ENDPOINT_URL` | R2/B2/MinIO | e.g. `https://<account_id>.r2.cloudflarestorage.com` (omit for AWS S3) |
| `S3_REGION` | no | `auto` for R2 (default when endpoint is set), e.g. `ap-southeast-1` for AWS |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | for cloud | Bucket API credentials (read + write on that bucket only) |
| `S3_PREFIX` | no | Key prefix, default `detections/` → `detections/original/x.jpg` |
| `S3_PUBLIC_BASE_URL` | no | If the bucket has a public / custom domain, URLs become `<base>/<key>`. Otherwise the bucket stays private and the frontend gets presigned URLs. |
| `S3_URL_TTL` | no | Presigned URL lifetime in seconds, default 3600 |

### Example: Cloudflare R2 (PowerShell)

```powershell
$env:IMAGE_UPLOAD_API_KEY = "<long random string>"
$env:S3_BUCKET            = "iot-detections"
$env:S3_ENDPOINT_URL      = "https://<account_id>.r2.cloudflarestorage.com"
$env:S3_ACCESS_KEY_ID     = "<r2 access key>"
$env:S3_SECRET_ACCESS_KEY = "<r2 secret>"
uvicorn main:app --host 0.0.0.0 --port 8000
```

`--host 0.0.0.0` is needed so the Pi can reach the PC. Allow TCP 8000 in Windows Firewall.
When cloud is configured for the first time, images already on the PC are uploaded automatically.

## Endpoints

| Method | Path | |
|---|---|---|
| GET | `/api/health` | InfluxDB, storage and cloud status |
| GET | `/api/detections?hours=24&limit=100` | Detection history with image URLs, `*_image_available` and `*_image_location` (`cloud`/`local`/`pending`/`missing`) |
| GET | `/api/sensors/latest` | Latest environment / motion readings |
| POST | `/api/images/upload` | Pi upload: multipart `original`, `annotated` (files), `event_id`; header `X-API-Key` |
| GET | `/api/images/{original\|annotated}/{file}.jpg` | Redirects to cloud, or serves the PC copy |
| GET | `/api/images/status` | Counts of images by state, cloud configuration |

## Raspberry Pi

Copy `../raspberry_pi/image_uploader.py` to the Pi and call it after saving the JPGs. Instructions
are at the top of that file. Failed uploads are queued on the Pi and retried.

Quick test from any machine:

```bash
curl -X POST http://<PC-IP>:8000/api/images/upload \
  -H "X-API-Key: <IMAGE_UPLOAD_API_KEY>" \
  -F event_id=human_20261128_120000 \
  -F original=@human_20261128_120000.jpg \
  -F annotated=@annotated/human_20261128_120000.jpg
```
