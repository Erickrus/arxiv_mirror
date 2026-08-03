VERSION = "1.1"
VERSION_DATE = "2026-07-29"

import os
import glob
import json
import random
import requests
import time
import tornado.ioloop
import tornado.web
import tqdm


from bs4 import BeautifulSoup

static_dir = "static"
abs_dir = "abs"
pdf_dir = "pdf"


def _load_abs_repo():
    abs_repo = os.path.join(abs_dir, "abs.json")
    if os.path.exists(abs_repo):
        with open(abs_repo, "r") as f:
            data = json.loads(f.read())
        # migrate old format: {"file": "title"} -> {"file": {"title": ..., "added": ...}}
        migrated = False
        for key, val in list(data.items()):
            if isinstance(val, str):
                data[key] = {"title": val, "added": time.strftime("%Y-%m-%d %H:%M:%S")}
                migrated = True
        if migrated:
            _save_abs_repo(data)
        return data
    return {}


def _save_abs_repo(data):
    abs_repo = os.path.join(abs_dir, "abs.json")
    with open(abs_repo, "w") as f:
        f.write(json.dumps(data, indent=2, ensure_ascii=False))


def get_title(html_file):
    data = _load_abs_repo()
    if html_file in data:
        return data[html_file]["title"]
    entry = {"title": _get_title_direct(html_file), "added": time.strftime("%Y-%m-%d %H:%M:%S")}
    data[html_file] = entry
    _save_abs_repo(data)
    return entry["title"]


def get_added_time(html_file):
    data = _load_abs_repo()
    if html_file in data:
        return data[html_file].get("added", "2000-01-01 00:00:00")
    return "2000-01-01 00:00:00"

def _get_title_direct(html_file):
    with open(html_file, 'r', encoding='utf-8') as file:
        html_content = file.read()
    soup = BeautifulSoup(html_content, 'html.parser')
    title_element = soup.find(class_="title")
    if title_element:
        return title_element.get_text(strip=True).replace("Title:"," ")
    else:
        return ""

class PDFHandler(tornado.web.RequestHandler):
    def get(self, pdf_id):
        pdf_base_path = os.path.join(pdf_dir, pdf_id)
        pdf_files = list(sorted(glob.glob(f"{pdf_base_path}*.pdf")))
        if not pdf_files:
            self.set_status(404)
            self.write("PDF not found.")
            return
        latest_pdf = sorted(pdf_files)[-1]
        with open(latest_pdf, "rb") as f:
            self.set_header("Content-Type", "application/pdf")
            self.write(f.read())

def get_browse_version():
    browse_dir = os.path.join(static_dir, "browse")
    if os.path.isdir(browse_dir):
        versions = os.listdir(browse_dir)
        if versions:
            return versions[0]
    return "0.3.4"


def get_header():
    v = get_browse_version()
    return f'''
<link rel="stylesheet" type="text/css" media="screen" href="/static/browse/{v}/css/arXiv.css" />

<div class="columns is-vcentered is-hidden-mobile" id="cu-identity" style="">
    <div class="column" id="cu-logo">
        <a href="https://www.cornell.edu/">
            <img src="/static/browse/{v}/images/icons/cu/cornell-reduced-white-SMALL.svg" alt="Cornell University">
        </a>
    </div>

    <div class="column">
        <h1 align="center" style="margin:0; display:inline-block; line-height:1.5; color:#fff; font-size:1.2rem;">
            Arxiv Mirror
            <a id="sort-toggle" href="#"
               style="color:#fff; margin-left:6px; text-decoration:none; font-size:0.8rem;">
               &#9660;
            </a>
        </h1>
    </div>

    <div class="column"></div>
</div>

<div id="header" class="is-hidden-mobile">
    <a aria-hidden="true" href="#"></a>
    <div class="header-breadcrumbs is-hidden-mobile">
        <a href="/"><img src="/static/browse/{v}/images/arxiv-logo-one-color-white.svg" alt="arxiv logo" style="height:40px;"></a> <span>></span> Abstracts
    </div>
    <div class="search-block level-right">
        <form class="level-item mini-search" method="GET" action="https://arxiv.org/search">
            <div class="field has-addons">
                <div class="control">
                    <input class="input is-small" type="text" name="query" placeholder="Search..." aria-label="Search term or terms">
                    <p class="help"><a href="https://info.arxiv.org/help">Help</a> | <a href="https://arxiv.org/search/advanced">Advanced Search</a></p>
                </div>
            </div>
        </form>
    </div>
</div>
'''

stats_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "visits.json")


def load_visits():
    if not os.path.exists(stats_file):
        with open(stats_file, "w") as f:
            f.write("{}")
    with open(stats_file, "r") as f:
        return json.loads(f.read())


def record_visit(paper_id):
    visits = load_visits()
    if paper_id not in visits:
        visits[paper_id] = []
    visits[paper_id].append(time.strftime("%Y-%m-%d %H:%M:%S"))
    with open(stats_file, "w") as f:
        f.write(json.dumps(visits, indent=2))
    return len(visits[paper_id])


class AbsPageHandler(tornado.web.StaticFileHandler):
    def prepare(self):
        path = self.path_args[0] if self.path_args else ""
        if path.endswith(".html"):
            paper_id = path.replace(".html", "")
            count = record_visit(paper_id)
            print(f"Visited: {paper_id} (count: {count})")
        super().prepare()


class AbsHandler(tornado.web.RequestHandler):
    def get(self):
        # 1. Get current sort mode
        sort_mode = self.get_argument("sort", "name")
        if sort_mode not in {"name", "mtime"}:
            sort_mode = "name"

        # 2. Determine next sort mode (for toggle)
        next_sort = "mtime" if sort_mode == "name" else "name"

        # 3. Sort files
        html_files = glob.glob(os.path.join(abs_dir, "*.html"))
        if sort_mode == "name":
            html_files = sorted(html_files, key=lambda p: os.path.basename(p).lower())
            html_files = list(reversed(html_files))
        else:
            html_files = sorted(html_files, key=get_added_time, reverse=True)

        # 4. Inject toggle script
        toggle_js = f'''
        <script>
        document.addEventListener("DOMContentLoaded", function() {{
            const toggle = document.getElementById("sort-toggle");
            toggle.addEventListener("click", function(e) {{
                e.preventDefault();
                const url = new URL(window.location);
                url.searchParams.set("sort", "{next_sort}");
                window.location = url;
            }});
        }});
        </script>
        '''

        # 5. Render
        visits = load_visits()
        counts = {paper_id: len(ts) for paper_id, ts in visits.items()}
        max_count = max(counts.values()) if counts else 1

        def heat_indicator(count):
            if count == 0:
                return '<span style="display:inline-block; width:1.2em; text-align:center;"> </span>'
            level = count / max_count
            if level <= 0.25:
                color = "#4dabf7"
            elif level <= 0.5:
                color = "#ffd43b"
            elif level <= 0.75:
                color = "#ff922b"
            else:
                color = "#f03e3e"
            bars = "▏▎▍▌▋▊▉█"
            idx = min(int(level * (len(bars) - 1)), len(bars) - 1)
            return f'<span style="display:inline-block; width:1.2em; text-align:center; color:{color};">{bars[idx]}</span>'

        self.write(f"<html><head></head><body>{get_header()}")
        self.write("<ul style='list-style:none; padding-left:20px; margin-top:20px; font-family:monospace;'>")
        for html_file in html_files:
            fname = os.path.basename(html_file)
            paper_id = fname.replace(".html", "")
            link = f"/abs/{fname}"
            title = get_title(html_file)
            count = counts.get(paper_id, 0)
            indicator = heat_indicator(count)
            self.write(f'<li>{indicator} <a href="{link}">{paper_id}</a> {title}</li>')
        self.write("</ul>")
        self.write(toggle_js)
        self.write("</body></html>")


class SilentHandler(tornado.web.RequestHandler):
    def get(self, *args):
        self.finish()


def make_app():
    return tornado.web.Application([
        (r'/(favicon.ico)', tornado.web.StaticFileHandler, {"path": ""}),
        (r"/\.well-known/.*", SilentHandler),
        (r"/static/(.*)", tornado.web.StaticFileHandler, {"path": static_dir}),
        (r"/", AbsHandler),
        (r"/abs/", AbsHandler),
        (r"/abs/(.*)", AbsPageHandler, {"path": abs_dir}),
        (r"/pdf/([0-9.]+)", PDFHandler),
    ])

def download(abs_url, abs_filename):
    x = requests.get(abs_url)
    with open(abs_filename, "w") as f:
        f.write(x.text)

def sync_abs():
    from concurrent.futures import ThreadPoolExecutor, as_completed

    filenames = list(sorted(glob.glob(os.path.join(pdf_dir, "*.pdf"))))
    tasks = []
    for filename in filenames:
        filename = os.path.basename(filename)
        arxiv_id = filename[:-4]
        v = arxiv_id.find("v")
        if v >= 0:
            arxiv_id = arxiv_id[:v]
        abs_url = f"https://arxiv.org/abs/{arxiv_id}"
        abs_filename = os.path.join(abs_dir, f"{arxiv_id}.html")
        if not os.path.exists(abs_filename):
            tasks.append((abs_url, abs_filename))

    def _download_one(item):
        url, path = item
        download(url, path)
        time.sleep(random.randint(1, 3))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_download_one, t) for t in tasks]
        for _ in tqdm.tqdm(as_completed(futures), total=len(futures)):
            pass

def download_binary(url, filename):
    if os.path.exists(filename):
        return
    try:
        print(url, '=>', filename)
        response = requests.get(url, stream=True)
        response.raise_for_status()
        with open(filename, 'wb') as file:
            for chunk in response.iter_content(chunk_size=8192):  # Use chunks to avoid loading large files into memory
                file.write(chunk)
    except requests.exceptions.RequestException as e:
        print(f"Error downloading file: {e}")

def discover_static_resources(sample_url="https://arxiv.org/abs/2301.00001"):
    import re
    response = requests.get(sample_url)
    response.raise_for_status()
    html = response.text
    paths = set()
    for match in re.findall(r'(?:href|src)=["\'](/static/[^"\'?]+)', html):
        paths.add(match.lstrip("/"))
    return sorted(paths)


def discover_css_resources(css_files):
    import re
    extra = set()
    for css_path in css_files:
        if not os.path.exists(css_path):
            continue
        with open(css_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        css_dir = os.path.dirname(css_path)
        for match in re.findall(r'url\(["\']?([^"\')?#]+)', content):
            if match.startswith("http") or match.startswith("data:"):
                continue
            resolved = os.path.normpath(os.path.join(css_dir, match))
            if resolved.startswith("static/"):
                extra.add(resolved)
    return sorted(extra)


def install():
    os.makedirs("abs", exist_ok=True)
    os.makedirs("pdf", exist_ok=True)

    print("Discovering static resources from arxiv.org...")
    resources = discover_static_resources()
    print(f"Found {len(resources)} resources from HTML")

    favicon_path = None
    for res in resources:
        local_path = res
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        url = f"https://arxiv.org/{res}"
        download_binary(url, local_path)
        if "favicon-16x16.png" in res:
            favicon_path = local_path

    if favicon_path:
        download_binary(f"https://arxiv.org/{favicon_path}", "favicon.ico")

    css_files = glob.glob("static/**/*.css", recursive=True)
    css_resources = discover_css_resources(css_files)
    if css_resources:
        print(f"Found {len(css_resources)} resources from CSS (fonts, images)")
        for res in css_resources:
            os.makedirs(os.path.dirname(res), exist_ok=True)
            download_binary(f"https://arxiv.org/{res}", res)

    header_html = get_header()
    import re
    for match in re.findall(r'(?:href|src)="(/static/[^"?]+)', header_html):
        path = match.lstrip("/")
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            download_binary(f"https://arxiv.org/{path}", path)


def is_online():
    try:
        requests.head("https://arxiv.org", timeout=5)
        return True
    except Exception:
        return False


if __name__ == "__main__":
    print(f"arxiv_mirror v{VERSION} ({VERSION_DATE})")
    if is_online():
        install()
        sync_abs()
    else:
        print("Cannot reach arxiv.org, running in offline mode.")
    app = make_app()
    app.listen(9000)
    print("arxiv.org mirror is running: http://localhost:9000")
    tornado.ioloop.IOLoop.current().start()

