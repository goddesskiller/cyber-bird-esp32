"""
赛博鸟叫（PERCH 双模式）轻量 BirdNET HTTP 后端服务
- 供 ESP32-S3 通过 iPhone 热点 / Wi-Fi 主动 HTTP POST 上传 48kHz PCM 音频识鸟
- 纯本地免费 BirdNET 推理（无需任何收费 API Key）
- 自动匹配花叔鸟贴纸并转为 224x224 RGB565，供 ESP32 自动下载缓存到 TF 卡

启动方式：
  .\\.venv\\Scripts\\python.exe -m uvicorn server.birdnet_server:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import os
import tempfile
import wave
from pathlib import Path
from typing import Optional, Tuple

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse

from server.bird_assets import BIRDS_CACHE_DIR, BirdCatalog, safe_scientific_name

app = FastAPI(title="Cyber Bird (PERCH) BirdNET HTTP Server", version="1.0.0")
catalog = BirdCatalog()

_birdnet_model = None
_birdnet_backend_name = "unloaded"


def _load_birdnet():
    """惰性加载 BirdNET 模型（兼容 birdnet >= 0.2 / 1.x）。"""
    global _birdnet_model, _birdnet_backend_name
    if _birdnet_model is not None:
        return _birdnet_model
    try:
        import birdnet  # type: ignore

        if hasattr(birdnet, "load"):
            try:
                _birdnet_model = birdnet.load("acoustic", "2.4", "tf", library="litert")
                _birdnet_backend_name = "birdnet.load(2.4, litert)"
            except TypeError:
                _birdnet_model = birdnet.load("acoustic", "2.4", "tf")
                _birdnet_backend_name = "birdnet.load(2.4)"
            return _birdnet_model
    except Exception as exc:
        print(f"[birdnet] birdnet.load 加载失败，尝试备用接口: {exc}", flush=True)

    try:
        from birdnetlib.analyzer import Analyzer  # type: ignore

        _birdnet_model = Analyzer()
        _birdnet_backend_name = "birdnetlib.Analyzer"
        return _birdnet_model
    except Exception as exc:
        raise RuntimeError(
            "未安装可用的 BirdNET 推理库。请先在虚拟环境中安装 birdnet 或 birdnetlib，"
            f"详见调试手册。底层错误: {exc}"
        ) from exc


def _predict_wav(wav_path: Path, min_conf: float) -> Optional[Tuple[str, str, float]]:
    """
    对 WAV 文件执行 BirdNET 推理，返回 (scientific_name, english_name, confidence) 或 None。
    """
    model = _load_birdnet()

    # 1. 新版 birdnet>=0.2 / 1.x API
    if _birdnet_backend_name.startswith("birdnet.load"):
        preds = model.predict(str(wav_path))
        best = None
        # birdnet 1.x 返回对象通常支持 to_structured_array / to_dataframe 或迭代
        if hasattr(preds, "to_dataframe"):
            df = preds.to_dataframe()
            if len(df) > 0:
                df = df.sort_values(by="confidence", ascending=False)
                row = df.iloc[0]
                conf = float(row["confidence"])
                if conf >= min_conf:
                    label = str(row.get("species_name", ""))
                    if "_" in label:
                        sci, en = label.split("_", 1)
                    else:
                        sci, en = label, label
                    best = (sci.strip(), en.strip(), conf)
            return best
        # 兼容列表/字典结构
        rows = getattr(preds, "predictions", preds)
        for item in rows:
            conf = float(item.get("confidence", 0.0)) if isinstance(item, dict) else 0.0
            if conf >= min_conf and (best is None or conf > best[2]):
                sci = item.get("scientific_name", "")
                en = item.get("common_name", sci)
                best = (sci, en, conf)
        return best

    # 2. birdnetlib Analyzer API
    from birdnetlib import Recording  # type: ignore

    rec = Recording(model, str(wav_path), min_conf=min_conf)
    rec.analyze()
    if not rec.detections:
        return None
    top = max(rec.detections, key=lambda d: float(d.get("confidence", 0.0)))
    return (
        str(top.get("scientific_name", "")),
        str(top.get("common_name", "")),
        float(top.get("confidence", 0.0)),
    )


def _pcm_or_wav_to_temp_wav(raw: bytes, sample_rate: int) -> Path:
    fd, tmp_name = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    path = Path(tmp_name)
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        path.write_bytes(raw)
        return path
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(raw)
    return path


@app.on_event("startup")
def on_startup() -> None:
    try:
        catalog.ensure_huashu_index()
    except Exception as exc:
        print(f"[startup] 预加载花叔索引失败（将在首次请求时重试）: {exc}", flush=True)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return """
<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>赛博鸟叫 BirdNET 后端测试</title></head>
<body style="font-family:sans-serif;max-width:600px;margin:40px auto;line-height:1.6">
  <h2>赛博鸟叫 · BirdNET HTTP 后端运行中</h2>
  <p>上传一段鸟叫 <code>.wav</code> 文件测试识别接口：</p>
  <form id="f">
    <input type="file" id="file" accept=".wav,audio/wav" required />
    <button type="submit">开始识别</button>
  </form>
  <pre id="out" style="background:#f4f4f4;padding:12px;border-radius:6px;margin-top:16px;"></pre>
  <script>
    document.getElementById('f').onsubmit = async (e) => {
      e.preventDefault();
      const file = document.getElementById('file').files[0];
      const out = document.getElementById('out');
      out.textContent = '识别中...';
      const resp = await fetch('/api/identify?sr=48000&min_conf=0.25', {
        method: 'POST',
        headers: {'Content-Type': 'application/octet-stream'},
        body: await file.arrayBuffer()
      });
      out.textContent = await resp.text();
    };
  </script>
</body>
</html>
"""


@app.get("/health", response_class=PlainTextResponse)
def health() -> str:
    return f"ok=1\nbackend={_birdnet_backend_name}\n"


@app.post("/api/identify", response_class=PlainTextResponse)
async def identify(
    request: Request,
    sr: int = Query(48000, ge=8000, le=96000),
    min_conf: float = Query(0.30, ge=0.05, le=0.99),
) -> str:
    raw = await request.body()
    if not raw:
        return "ok=0\nerror=音频数据为空\n"

    wav_path = _pcm_or_wav_to_temp_wav(raw, sr)
    try:
        hit = _predict_wav(wav_path, min_conf=min_conf)
    except Exception as exc:
        return f"ok=0\nerror={str(exc)[:60]}\n"
    finally:
        try:
            wav_path.unlink(missing_ok=True)
        except OSError:
            pass

    if not hit:
        return "ok=1\nfound=0\n"

    sci, en, conf = hit
    info = catalog.prepare_bird_cache(sci, fallback_en=en)

    lines = [
        "ok=1",
        "found=1",
        f"confidence={conf:.4f}",
        f"speciesIndex={info['speciesIndex']}",
        f"hasSticker={1 if info['hasSticker'] else 0}",
        f"safeName={info['safeName']}",
        f"scientific={info['scientific']}",
        f"zh={info['zh']}",
        f"en={info['en']}",
        f"authority={info['authority']}",
        f"authorityYear={info['authorityYear']}",
    ]
    return "\n".join(lines) + "\n"


@app.get("/api/meta/{safe_name}")
def get_meta(safe_name: str) -> Response:
    clean = safe_scientific_name(safe_name)
    path = BIRDS_CACHE_DIR / clean / "meta.txt"
    if not path.exists():
        return Response(status_code=404, content=b"not found")
    return Response(content=path.read_bytes(), media_type="text/plain; charset=utf-8")


@app.get("/api/sticker/{safe_name}")
def get_sticker(safe_name: str) -> Response:
    clean = safe_scientific_name(safe_name)
    path = BIRDS_CACHE_DIR / clean / "sticker.rgb565"
    if not path.exists():
        return Response(status_code=404, content=b"not found")
    return Response(content=path.read_bytes(), media_type="application/octet-stream")
