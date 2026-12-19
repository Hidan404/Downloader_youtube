
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin


URL = "https://www.xvideos.com/history#5"

# COLE AQUI o valor de Cookie da requisição feita pelo seu navegador.
#
# DevTools:
# Network
# -> recarregue a página
# -> clique na requisição /history
# -> Headers
# -> Request Headers
# -> Cookie
#
# NÃO envie esse valor para mim.
COOKIE = ""


headers = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/154.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;"
        "q=0.9,image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.xvideos.com/",
}

if COOKIE:
    headers["Cookie"] = COOKIE


session = requests.Session()
session.headers.update(headers)

# O fragmento #5 NÃO é enviado ao servidor.
request_url = "https://www.xvideos.com/video.omkktkdcf1e/arrombando_a_buceta_e_enchendo_de_leite_o_cuzinho_plugado_da_cacheadinha_gostosa_-_completo_no_red"

response = session.get(
    request_url,
    timeout=30,
    allow_redirects=True,
)

print("=" * 70)
print("STATUS:", response.status_code)
print("URL FINAL:", response.url)
print("CONTENT-TYPE:", response.headers.get("Content-Type"))
print("TAMANHO HTML:", len(response.text))
print("=" * 70)


soup = BeautifulSoup(response.text, "html.parser")


title = soup.title.get_text(" ", strip=True) if soup.title else ""
print("TITLE:", title)

imgs = soup.find_all("img")

print("TOTAL <img>:", len(imgs))
print(
    "data-videoid:",
    len(soup.find_all("img", attrs={"data-videoid": True}))
)
print(
    "data-pvv:",
    len(soup.find_all("img", attrs={"data-pvv": True}))
)

print("=" * 70)


videos = []

for img in soup.find_all("img"):
    video_id = img.get("data-videoid")
    pvv = img.get("data-pvv")

    if not video_id and not pvv:
        continue

    if pvv:
        pvv = urljoin(request_url, pvv)

    item = {
        "video_id": video_id,
        "pvv": pvv,
        "src": urljoin(request_url, img.get("src"))
        if img.get("src")
        else None,
        "id": img.get("id"),
    }

    videos.append(item)

    if len(videos) >= 50:
        break


print(f"VÍDEOS ENCONTRADOS: {len(videos)}")
print("=" * 70)

for i, video in enumerate(videos, start=1):
    print(f"\n[{i}]")
    print("video_id:", video["video_id"])
    print("pvv:", video["pvv"])
    print("src:", video["src"])
    print("id:", video["id"])


# Salva o HTML recebido pelo requests
with open("debug_history.html", "w", encoding="utf-8") as f:
    f.write(response.text)

print("\nHTML salvo em: debug_history.html")

