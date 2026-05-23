import json
import os
import queue
import requests
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from flask import Flask, Response, render_template, request
from dotenv import load_dotenv

from keywords import generate_keywords, translate_names
from scraper import search_doorzo


def fetch_jpy_twd_rate() -> float:
    try:
        resp = requests.get("https://open.er-api.com/v6/latest/JPY", timeout=5)
        return float(resp.json()["rates"]["TWD"])
    except Exception:
        return 0.22

load_dotenv(Path(__file__).parent / ".env", override=True)

app = Flask(__name__)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/search")
def search():
    keyword = request.args.get("keyword", "").strip()
    min_price = max(0, int(request.args.get("min_price", 500)))
    max_pages = min(5, max(1, int(request.args.get("max_pages", 2))))

    if not keyword:
        return Response(
            'data: {"type":"fatal","message":"Keyword is required"}\n\n',
            mimetype="text/event-stream",
        )

    def stream():
        try:
            kws = generate_keywords(keyword)
            yield f"data: {json.dumps({'type': 'keywords', 'data': kws})}\n\n"

            rate = fetch_jpy_twd_rate()
            yield f"data: {json.dumps({'type': 'rate', 'jpy_twd': rate})}\n\n"

            # Show all keywords as "searching" immediately before parallel work starts
            for kw in kws:
                yield f"data: {json.dumps({'type': 'searching', 'keyword': kw})}\n\n"

            seen_urls: set[str] = set()
            total = 0
            result_q: queue.Queue = queue.Queue()

            def worker(kw):
                try:
                    items = search_doorzo(kw, min_price=min_price, max_pages=max_pages)
                    if items:
                        names = [item["name"] for item in items]
                        translations = translate_names(names)
                        for item, zh in zip(items, translations):
                            item["name_zh"] = zh
                    result_q.put(("ok", kw, items, None))
                except Exception as exc:
                    result_q.put(("error", kw, [], str(exc)))

            with ThreadPoolExecutor(max_workers=min(3, len(kws))) as executor:
                for kw in kws:
                    executor.submit(worker, kw)

                for _ in kws:
                    try:
                        status, kw, items, err = result_q.get(timeout=120)
                    except queue.Empty:
                        break

                    if status == "error":
                        yield f"data: {json.dumps({'type': 'error', 'keyword': kw, 'message': err})}\n\n"
                    else:
                        new_items = [item for item in items if item["url"] not in seen_urls]
                        for item in new_items:
                            seen_urls.add(item["url"])
                        total += len(new_items)
                        if new_items:
                            yield f"data: {json.dumps({'type': 'items', 'items': new_items, 'keyword': kw})}\n\n"
                        yield f"data: {json.dumps({'type': 'keyword_done', 'keyword': kw, 'count': len(new_items)})}\n\n"

            yield f"data: {json.dumps({'type': 'done', 'total': total})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'fatal', 'message': str(exc)})}\n\n"

    return Response(
        stream(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5001))
    debug = os.getenv("FLASK_ENV") != "production"
    app.run(host="0.0.0.0", port=port, debug=debug)
