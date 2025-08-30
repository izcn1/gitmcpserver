from fastapi import FastAPI
from pydantic import BaseModel
import requests, tempfile, zipfile, os, shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
from dotenv import load_dotenv

# -----------------------
# .env dosyasını yükle
# -----------------------
load_dotenv()
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
if not GITHUB_TOKEN:
    raise Exception("GITHUB_TOKEN ortam değişkeni bulunamadı! .env dosyasını kontrol et.")
headers = {"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3+json"}

app = FastAPI()

# -----------------------
# MCP JSON-RPC request model
# -----------------------
class MCPRequest(BaseModel):
    method: str
    params: dict

# -----------------------
# Helper Functions
# -----------------------
def fetch_repo_zip(owner, repo):
    url = f"https://api.github.com/repos/{owner}/{repo}/zipball"
    response = requests.get(url, headers=headers, stream=True)
    tmpdir = tempfile.mkdtemp()
    zip_path = os.path.join(tmpdir, f"{repo}.zip")
    with open(zip_path, "wb") as f:
        for chunk in response.iter_content(chunk_size=128):
            f.write(chunk)
    with zipfile.ZipFile(zip_path, "r") as zip_ref:
        zip_ref.extractall(tmpdir)
    return tmpdir

def analyze_repo_folder(folder_path):
    ext_counter = Counter()
    line_count = 0
    for root, _, files in os.walk(folder_path):
        for f in files:
            path = os.path.join(root, f)
            ext = os.path.splitext(f)[1]
            ext_counter[ext] += 1
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as file:
                    for _ in file:
                        line_count += 1
            except:
                pass
    return {"total_lines": line_count, "file_types": dict(ext_counter)}

def summarize_readme(owner, repo):
    url = f"https://api.github.com/repos/{owner}/{repo}/readme"
    response = requests.get(url, headers={**headers, "Accept": "application/vnd.github.v3.raw"})
    if response.status_code != 200:
        return "README bulunamadı."
    content = response.text
    summary = "\n".join(content.splitlines()[:5])
    if len(summary) > 500:
        summary = summary[:500] + "..."
    return summary

# -----------------------
# MCP Methods
# -----------------------
def search_github_repos(params):
    query = params.get("query")
    max_results = params.get("max_results", 5)
    url = f"https://api.github.com/search/repositories?q={query}&sort=stars&order=desc&per_page={max_results}"
    response = requests.get(url, headers=headers)
    data = response.json()
    repos = []
    for item in data.get("items", []):
        repos.append({
            "name": item["full_name"],
            "url": item["html_url"],
            "description": item.get("description"),
            "stars": item["stargazers_count"],
            "owner": item["owner"]["login"],
            "repo_name": item["name"]
        })
    return {"query": query, "results": repos}

def process_single_repo(repo):
    owner = repo["owner"]
    repo_name = repo["repo_name"]
    try:
        folder = fetch_repo_zip(owner, repo_name)
        analysis = analyze_repo_folder(folder)
        readme_summary = summarize_readme(owner, repo_name)
        shutil.rmtree(folder)  # Temp klasörü temizle
    except Exception as e:
        analysis = {"error": str(e)}
        readme_summary = "Hata oluştu"
    return {**repo, "analysis": analysis, "readme_summary": readme_summary}

def full_pipeline_parallel(params):
    search_results = search_github_repos(params)["results"]
    enriched_results = []

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(process_single_repo, repo) for repo in search_results]
        for future in as_completed(futures):
            enriched_results.append(future.result())

    return {"query": params.get("query"), "results": enriched_results}

# MCP method registry
METHODS = {
    "search_github_repos": search_github_repos,
    "full_pipeline": full_pipeline_parallel
}

# -----------------------
# MCP endpoint
# -----------------------
@app.post("/mcp")
def mcp_endpoint(request: MCPRequest):
    method_func = METHODS.get(request.method)
    if not method_func:
        return {"error": f"Method {request.method} not found."}
    result = method_func(request.params)
    return {"method": request.method, "result": result}

# -----------------------
# CLI Kullanıcı Arayüzü
# -----------------------
def cli_loop():
    import time
    print("💡 Yazılımcı MCP server çalışıyor. Çıkmak için Ctrl+C")
    while True:
        try:
            query = input("\n🔹 Fikir/uygulama girişi: ")
            if not query.strip():
                continue
            print("\n🚀 İşlem başlatılıyor...")
            result = full_pipeline_parallel({"query": query, "max_results": 3})
            print("\n✅ Sonuçlar:")
            for repo in result["results"]:
                print(f"\nRepo: {repo['name']}")
                print(f"URL: {repo['url']}")
                print(f"Stars: {repo['stars']}")
                print(f"Description: {repo['description']}")
                print(f"Toplam Satır: {repo['analysis'].get('total_lines', 'Hata')}")
                print(f"Dosya Türleri: {repo['analysis'].get('file_types', {})}")
                print(f"README Özet: {repo['readme_summary'][:300]}...")
        except KeyboardInterrupt:
            print("\nÇıkılıyor...")
            break
        except Exception as e:
            print(f"Hata: {e}")
        time.sleep(1)

# MCP server ve CLI aynı anda çalışacak
def start_cli_in_thread():
    thread = threading.Thread(target=cli_loop, daemon=True)
    thread.start()

start_cli_in_thread()
