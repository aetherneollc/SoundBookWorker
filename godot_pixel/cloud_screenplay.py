"""Optional single-request cloud screenplay, with local validation."""
import json
import re
import urllib.request
import urllib.error

import os
from pathlib import Path

from local_credentials import planner_key

DEFAULT_MODELHUB_BASE_URL = "https://modelhub.hero-30b.workers.dev/v1"
MODELS = {"modelhub": "auto/free", "siliconflow": "auto/free", "gemini": "gemini-2.5-flash"}


def modelhub_base_url():
    raw = (os.getenv("MODELHUB_BASE_URL") or "").strip()
    if not raw:
        repo = Path(__file__).resolve().parent.parent
        for path in (repo / ".env", repo / ".dev.vars", repo.parent / "SoundBookCF" / ".dev.vars", repo.parent / "SoundBookCF" / "studio_app" / ".env"):
            try:
                for line in path.read_text(encoding="utf-8-sig").splitlines():
                    s = line.strip()
                    if s.startswith("MODELHUB_BASE_URL="):
                        raw = s.split("=", 1)[1].strip().strip("\"'")
                        break
            except OSError:
                continue
            if raw:
                break
    raw = raw.rstrip("/")
    if not raw or "siliconflow.cn" in raw.lower():
        return DEFAULT_MODELHUB_BASE_URL
    if raw.endswith("/mcp"):
        raw = raw[:-4] + "/v1"
    if not raw.endswith("/v1"):
        raw = raw + "/v1"
    return raw


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def validate(value, schema):
    kind = schema["type"]
    if type(value) is not {"string":str,"array":list,"object":dict}[kind]:
        raise ValueError("云端剧本字段类型不符")
    if kind == "object":
        if set(value) != set(schema["properties"]):
            raise ValueError("云端剧本字段不完整")
        for k, v in value.items():
            validate(v, schema["properties"][k])
    elif kind == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise ValueError("场数或节拍数量错误")
        for item in value:
            validate(item, schema["items"])
    elif not value.strip() or len(value)>64 or ("enum" in schema and value not in schema["enum"]):
        raise ValueError("剧本内容超长、为空或枚举错误")


def request_script(provider, model, prompt, schema):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?",model):
        raise ValueError("模型名称无效")
    # Exact IDs only. Never route an unknown model or a paid Pro alias.
    if provider not in MODELS or model != MODELS[provider]:
        raise ValueError("模型不在当前平台的许可名单内")
    key = planner_key(provider)
    if not key:
        raise RuntimeError("缺少对应平台凭据")
    headers = {"Content-Type":"application/json"}
    prompt += "\n输出前逐句核对亲属关系、谁亲历了事件、日期和结局。禁止角色朗读场景描述。只输出满足下列 JSON Schema 的对象。\n"+json.dumps(schema,ensure_ascii=False)
    if provider in ("modelhub", "siliconflow"):
        url = modelhub_base_url() + "/chat/completions"
        headers["Authorization"] = "Bearer " + key
        body = dict(model=model, messages=[dict(role="user", content=prompt)], temperature=.35,
                    max_tokens=4096, response_format={"type": "json_object"})
    elif provider=="gemini":
        url=f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers["x-goog-api-key"]=key
        body=dict(contents=[dict(parts=[dict(text=prompt)])],
                  generationConfig=dict(responseMimeType="application/json",temperature=.35,maxOutputTokens=8192))
    else:
        raise ValueError("未知平台")
    req=urllib.request.Request(url,json.dumps(body,ensure_ascii=False).encode(),headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=45) as r:
            result=json.loads(r.read(1_000_000))
        if provider in ("modelhub", "siliconflow"):
            raw=result["choices"][0]["message"]["content"]
        else:
            raw=result["candidates"][0]["content"]["parts"][-1]["text"]
        doc=json.loads(raw)
        validate(doc,schema)
        return doc
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{provider} HTTP {exc.code}") from None
    except (OSError,ValueError,KeyError,IndexError,TypeError) as exc:
        raise RuntimeError(f"{provider} 请求或结构校验失败 {type(exc).__name__}") from None
