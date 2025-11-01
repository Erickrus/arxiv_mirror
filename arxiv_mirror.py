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


def get_title(html_file):
    abs_repo = os.path.join(abs_dir, "abs.json")
    data = {}
    if os.path.exists(abs_repo):
        with open(abs_repo, "r") as f:
            data = json.loads(f.read())
        if html_file in data:
            return data[html_file]
    data[html_file] = _get_title_direct(html_file)
    with open(abs_repo, "w") as f:
        f.write(json.dumps(data, indent=2, ensure_ascii=False))
    return data[html_file]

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

header = '''
<link rel="stylesheet" type="text/css" media="screen" href="/static/browse/0.3.4/css/arXiv.css" />

<div class="columns is-vcentered is-hidden-mobile" id="cu-identity" style="">
    <div class="column" id="cu-logo">
        <a href="https://www.cornell.edu/">
            <img src="/static/browse/0.3.4/images/icons/cu/cornell-reduced-white-SMALL.svg" alt="Cornell University">
        </a>
    </div>

    <div class="column">
        <h1 align="center" style="margin:0; display:inline-block; line-height:1.5; color:#fff; font-size:1.2rem;">
            Arxiv Mirror
            <a id="sort-toggle" href="#" 
               style="color:#fff; margin-left:6px; text-decoration:none; font-size:0.8rem;">
               ▼
            </a>
        </h1>
    </div>

    <div class="column"></div>
</div>

<div id="header" class="is-hidden-mobile">
    <a aria-hidden="true" href="#"></a>
    <div class="header-breadcrumbs is-hidden-mobile">
        <a href="/"><img src="/static/browse/0.3.4/images/arxiv-logo-one-color-white.svg" alt="arxiv logo" style="height:40px;"></a> <span>></span> Abstracts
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
            html_files = sorted(html_files, key=os.path.getmtime, reverse=True)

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
        self.write(f"<html><head></head><body>{header}")
        self.write("<ul style='list-style:none; padding-left:20px; margin-top:20px;'>")
        for html_file in html_files:
            fname = os.path.basename(html_file)
            link = f"/abs/{fname}"
            title = get_title(html_file)
            self.write(f'<li><a href="{link}">{fname.replace(".html", "")}</a> {title}</li>')
        self.write("</ul>")
        self.write(toggle_js)
        self.write("</body></html>")


def make_app():
    return tornado.web.Application([
        (r'/(favicon.ico)', tornado.web.StaticFileHandler, {"path": ""}),
        (r"/static/(.*)", tornado.web.StaticFileHandler, {"path": static_dir}),
        (r"/", AbsHandler),
        (r"/abs/", AbsHandler),
        (r"/abs/(.*)", tornado.web.StaticFileHandler, {"path": abs_dir}),
        (r"/pdf/([0-9.]+)", PDFHandler),
    ])

def download(abs_url, abs_filename):
    x = requests.get(abs_url)
    with open(abs_filename, "w") as f:
        f.write(x.text)

def sync_abs():
    filenames = list(sorted(glob.glob(os.path.join(pdf_dir, "*.pdf"))))
    for filename in tqdm.tqdm(filenames):
        filename = os.path.basename(filename)
        arxiv_id = filename[:-4]
        v = arxiv_id.find("v")
        if v >= 0:
            arxiv_id = arxiv_id[:v]
        abs_url = f"https://arxiv.org/abs/{arxiv_id}"
        abs_filename = os.path.join(abs_dir, f"{arxiv_id}.html")
        if not os.path.exists(abs_filename):
            download(abs_url, abs_filename)
            time.sleep(random.randint(1,5))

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

def install():
    os.makedirs("abs", exist_ok = True)
    os.makedirs("pdf", exist_ok = True)
    os.makedirs("static", exist_ok = True)
    os.makedirs("static/browse", exist_ok = True)
    os.makedirs("static/browse/0.3.4", exist_ok = True)
    os.makedirs("static/browse/0.3.4/css", exist_ok = True)
    os.makedirs("static/browse/0.3.4/images", exist_ok = True)
    os.makedirs("static/browse/0.3.4/images/icons", exist_ok = True)
    os.makedirs("static/browse/0.3.4/images/icons/cu", exist_ok = True)
    os.makedirs("static/browse/0.3.4/images/icons/social", exist_ok = True)
    os.makedirs("static/browse/0.3.4/js", exist_ok = True)
    os.makedirs("static/base", exist_ok = True)
    os.makedirs("static/base/1.0.1", exist_ok = True)
    os.makedirs("static/base/1.0.1/css", exist_ok = True)
    os.makedirs("static/base/1.0.1/js", exist_ok = True)

    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/favicon-16x16.png", "favicon.ico")
    download_binary("https://arxiv.org/static/browse/0.3.4/css/tooltip.css", "static/browse/0.3.4/css/tooltip.css")
    download_binary("https://arxiv.org/static/browse/0.3.4/css/slider.css?v=1.14", "static/browse/0.3.4/css/slider.css")
    download_binary("https://arxiv.org/static/browse/0.3.4/css/browse_search.css", "static/browse/0.3.4/css/browse_search.css")
    download_binary("https://arxiv.org/static/browse/0.3.4/css/arXiv.css?v=20240822", "static/browse/0.3.4/css/arXiv.css")
    download_binary("https://arxiv.org/static/browse/0.3.4/css/arXiv-print.css?v=20200611", "static/browse/0.3.4/css/arXiv-print.css")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/favicon-16x16.png", "static/browse/0.3.4/images/icons/favicon-16x16.png")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/cu/cornell-reduced-white-SMALL.svg", "static/browse/0.3.4/images/icons/cu/cornell-reduced-white-SMALL.svg")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/close-slider.png", "static/browse/0.3.4/images/icons/close-slider.png")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/social/bibsonomy.png", "static/browse/0.3.4/images/icons/social/bibsonomy.png")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/social/reddit.png", "static/browse/0.3.4/images/icons/social/reddit.png")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/site.webmanifest", "static/browse/0.3.4/images/icons/site.webmanifest")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/smileybones-infinity-large.png", "static/browse/0.3.4/images/icons/smileybones-infinity-large.png")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/icons/favicon-32x32.png", "static/browse/0.3.4/images/icons/favicon-32x32.png")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/arxiv-logomark-small-white.svg", "static/browse/0.3.4/images/arxiv-logomark-small-white.svg")
    download_binary("https://arxiv.org/static/browse/0.3.4/images/arxiv-logo-one-color-white.svg", "static/browse/0.3.4/images/arxiv-logo-one-color-white.svg")
    download_binary("https://arxiv.org/static/browse/0.3.4/js/toggle-labs.js?20230622", "static/browse/0.3.4/js/toggle-labs.js")
    download_binary("https://arxiv.org/static/browse/0.3.4/js/cite.js", "static/browse/0.3.4/js/cite.js")
    download_binary("https://arxiv.org/static/browse/0.3.4/js/donate.js?v=1.11", "static/browse/0.3.4/js/donate.js")
    download_binary("https://arxiv.org/static/browse/0.3.4/js/mathjaxToggle.min.js", "static/browse/0.3.4/js/mathjaxToggle.min.js")
    download_binary("https://arxiv.org/static/browse/0.3.4/js/accordion.js", "static/browse/0.3.4/js/accordion.js")
    download_binary("https://arxiv.org/static/base/1.0.1/css/abs.css", "static/base/1.0.1/css/abs.css")
    download_binary("https://arxiv.org/static/base/1.0.1/js/member_acknowledgement.js", "static/base/1.0.1/js/member_acknowledgement.js")


if __name__ == "__main__":
    install()
    sync_abs()
    app = make_app()
    app.listen(9000)
    print("arxiv.org mirror is running: http://localhost:9000")
    tornado.ioloop.IOLoop.current().start()

