import atexit
import getpass
import glob
import os
import re
import shutil
import signal
import subprocess
import urllib.parse

from yt_dlp import YoutubeDL

# ---------------------------------------------------------------------------
# Cofre criptografado (gocryptfs)
#   VAULT_DIR -> onde os dados cifrados ficam guardados (ponto escondido, sempre presente)
#   MOUNT_DIR -> pasta visível com os vídeos; SÓ EXISTE enquanto o cofre está aberto
# ---------------------------------------------------------------------------
VAULT_DIR = os.path.expanduser("~/.yt_cofre")
MOUNT_DIR = os.path.expanduser("~/VídeosCofre")

# Configuração do diretório de saída (os vídeos são despejados dentro do cofre)
DOWNLOAD_DIR = MOUNT_DIR

# Configurações padrão do yt-dlp
YDL_OPTIONS = {
    'format': 'bestvideo+bestaudio/best',  # Melhor qualidade disponível
    'outtmpl': os.path.join(DOWNLOAD_DIR, '%(uploader)s/%(playlist_title)s/%(title)s.%(ext)s'),  # Organiza em pastas
    'noplaylist': False,  # Permite baixar playlists
    'quiet': False,
    'progress_hooks': [lambda d: print(f"[{d['status'].capitalize()}] {d.get('filename', '')}")],
}


# ---------------------------------------------------------------------------
# Controle do cofre
# ---------------------------------------------------------------------------
def _run(cmd):
    """Roda um comando e devolve o resultado sem poluir a tela."""
    return subprocess.run(cmd, capture_output=True, text=True)


def vault_is_open():
    """True se o cofre estiver montado (destravado)."""
    if not os.path.isdir(MOUNT_DIR):
        return False
    try:
        res = _run(["findmnt", "-n", "-o", "FSTYPE", "-T", MOUNT_DIR])
        if res.returncode == 0 and "gocryptfs" in res.stdout:
            return True
    except FileNotFoundError:
        pass
    return os.path.ismount(MOUNT_DIR)


def vault_unlock():
    """Desbloqueia (monta) o cofre pedindo a senha. True se abriu."""
    if vault_is_open():
        return True

    if shutil.which("gocryptfs") is None:
        print("[!] gocryptfs não está instalado. Instale com: sudo dnf install gocryptfs")
        return False

    if not os.path.isdir(VAULT_DIR):
        print(f"[!] O cofre ainda não foi criado em {VAULT_DIR}")
        print("    Crie uma única vez, rodando no terminal:  gocryptfs -init " + VAULT_DIR)
        return False

    password = getpass.getpass("Senha do cofre: ")
    os.makedirs(MOUNT_DIR, exist_ok=True)
    try:
        res = subprocess.run(
            ["gocryptfs", "-passfile", "/dev/stdin", VAULT_DIR, MOUNT_DIR],
            input=password + "\n",
            text=True,
            capture_output=True,
        )
    finally:
        password = None  # não deixa a senha em memória

    if res.returncode != 0:
        linhas = [l for l in (res.stderr or "").strip().splitlines() if l.strip()]
        detalhe = linhas[-1] if linhas else "erro desconhecido"
        print(f"[!] Não foi possível abrir o cofre: {detalhe}")
        try:
            os.rmdir(MOUNT_DIR)  # remove o mountpoint vazio que criamos
        except OSError:
            pass
        return False

    print(f"[✔] Cofre aberto. Pasta liberada: {MOUNT_DIR}")
    return True


def vault_lock():
    """Fecha (desmonta) o cofre e apaga a pasta visível. Pode ser chamada várias vezes."""
    if not os.path.isdir(MOUNT_DIR):
        return True

    estava_aberto = vault_is_open()

    if estava_aberto:
        res = _run(["fusermount", "-u", MOUNT_DIR])
        if res.returncode != 0:
            # Último recurso: desmontagem "preguiçosa" (some do explorer na hora;
            # arquivos já abertos só perdem o acesso quando forem fechados)
            res = _run(["fusermount", "-uz", MOUNT_DIR])
            if res.returncode != 0:
                detalhe = (res.stderr or "").strip() or "arquivos em uso"
                print(f"[!] Não foi possível fechar o cofre: {detalhe}")
                print("    Feche os arquivos abertos e use a opção [4] novamente.")
                return False
            print("[!] Cofre fechado (algum arquivo ainda estava aberto).")

    try:
        if not os.path.ismount(MOUNT_DIR):
            os.rmdir(MOUNT_DIR)  # some com a pasta do explorer
    except OSError:
        pass

    if estava_aberto:
        limpar_rastros()  # apaga recentes, miniaturas e histórico do VLC
    return True


def open_file_manager():
    """Abre o gerenciador de arquivos na pasta dos vídeos."""
    try:
        subprocess.Popen(
            ["xdg-open", MOUNT_DIR],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as e:
        print(f"[!] Não foi possível abrir o gerenciador de arquivos: {e}")


def ensure_vault_open():
    """Garante o cofre aberto antes de baixar algo."""
    if vault_is_open():
        return True
    print("[i] O cofre está fechado. Digite a senha para liberar o download.")
    return vault_unlock()


# ---------------------------------------------------------------------------
# Limpeza de rastros (arquivos recentes, miniaturas, histórico do VLC)
# ---------------------------------------------------------------------------
# Caminhos que não podem sobrar em lugar nenhum do PC
ALVOS = [
    MOUNT_DIR,  # pasta do cofre (sempre)
    os.path.expanduser("~/Documentos/Downloader_youtube/Downloads"),  # pasta antiga: rastros históricos
]


def _agulhas():
    """Caminhos-alvo nas duas formas como aparecem por aí: cru e percent-encoded."""
    agulhas = []
    for alvo in ALVOS:
        agulhas.append(alvo)
        agulhas.append(urllib.parse.quote(alvo, safe="/"))
    return agulhas


def _processo_rodando(nome):
    try:
        return subprocess.run(["pgrep", "-x", nome], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


def _escrever_atomico(caminho, texto):
    """Grava sem risco de deixar o arquivo pela metade."""
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(texto)
    os.replace(tmp, caminho)


def limpar_recentes():
    """Tira do 'Arquivos recentes' do Nautilus (e dos backups dele) as entradas dos alvos."""
    base = os.path.expanduser("~/.local/share/recently-used.xbel")
    agulhas = _agulhas()
    removidos = 0

    for caminho in [base] + sorted(glob.glob(base + ".*")):
        if not os.path.isfile(caminho):
            continue
        try:
            with open(caminho, "r", encoding="utf-8", errors="surrogateescape") as f:
                texto = f.read()
        except OSError:
            continue

        contagem = [0]

        def _filtro(m):
            if any(a in m.group(1) for a in agulhas):
                contagem[0] += 1
                return ""
            return m.group(0)

        # remove o bloco inteiro <bookmark ...> ... </bookmark>, preservando o resto byte a byte
        novo = re.sub(r'[ \t]*<bookmark href="([^"]*)".*?</bookmark>\n?',
                      _filtro, texto, flags=re.DOTALL)
        if contagem[0] and novo != texto:
            try:
                _escrever_atomico(caminho, novo)
                removidos += contagem[0]
            except OSError:
                pass

    return removidos


def _thumb_uri(dados):
    """Lê o Thumb::URI embutido num PNG de miniatura (fica sempre antes do IDAT)."""
    if dados[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    i, n = 8, len(dados)
    while i + 8 <= n:
        comprimento = int.from_bytes(dados[i:i + 4], "big")
        tipo = dados[i + 4:i + 8]
        if i + 12 + comprimento > n:
            break
        if tipo == b"tEXt":
            bloco = dados[i + 8:i + 8 + comprimento]
            if bloco.startswith(b"Thumb::URI\x00"):
                return bloco.split(b"\x00", 1)[1].decode("utf-8", "replace")
        elif tipo in (b"IDAT", b"IEND"):
            return None  # o URI viria antes: não é miniatura dos nossos alvos
        i += 12 + comprimento
    return None


def limpar_thumbnails():
    """Apaga as miniaturas geradas a partir de arquivos dos alvos (é o frame do vídeo)."""
    base = os.path.expanduser("~/.cache/thumbnails")
    if not os.path.isdir(base):
        return 0

    agulhas = _agulhas()
    removidos = 0
    for raiz, _dirs, arquivos in os.walk(base):
        for nome in arquivos:
            if not nome.endswith(".png"):
                continue
            caminho = os.path.join(raiz, nome)
            try:
                with open(caminho, "rb") as f:
                    uri = _thumb_uri(f.read())
            except OSError:
                continue
            if uri and any(a in uri for a in agulhas):
                try:
                    os.remove(caminho)
                    removidos += 1
                except OSError:
                    pass
    return removidos


def limpar_vlc():
    """Tira do histórico do VLC as URLs dos alvos (só com o VLC fechado)."""
    if _processo_rodando("vlc"):
        print("[i] VLC está aberto: o histórico dele será limpo no próximo fechamento.")
        return 0

    conf = os.path.expanduser("~/.config/vlc/vlc-qt-interface.conf")
    if not os.path.isfile(conf):
        return 0
    try:
        with open(conf, "r", encoding="utf-8", errors="surrogateescape") as f:
            linhas = f.read().split("\n")
    except OSError:
        return 0

    agulhas = _agulhas()
    removidos = 0
    dentro = False

    for idx, linha in enumerate(linhas):
        if linha.startswith("["):
            dentro = linha.strip() == "[RecentsMRL]"
            continue
        if not dentro or not linha.startswith("list="):
            continue

        itens = [x for x in linha[len("list="):].split(", ") if x]
        mantidos = [x for x in itens if not any(a in x for a in agulhas)]
        if len(mantidos) == len(itens):
            return 0  # nenhum alvo nesta linha
        removidos = len(itens) - len(mantidos)
        linhas[idx] = "list=" + ", ".join(mantidos)

        # a lista de tempos tem um valor por vídeo: remove na mesma posição
        for j in range(idx + 1, min(idx + 3, len(linhas))):
            if linhas[j].startswith("times="):
                tempos = [x.strip() for x in linhas[j][len("times="):].split(",") if x.strip()]
                if len(tempos) == len(itens):
                    linhas[j] = "times=" + ", ".join(
                        t for t, item in zip(tempos, itens)
                        if not any(a in item for a in agulhas))
                break
        break

    if removidos:
        try:
            _escrever_atomico(conf, "\n".join(linhas))
        except OSError:
            return 0
    return removidos


def limpar_rastros(com_thumbnails=True):
    """Apaga os rastros que ficam no PC depois que o cofre fecha. Retorna o total."""
    n_recentes = limpar_recentes()
    n_thumbs = limpar_thumbnails() if com_thumbnails else 0
    n_vlc = limpar_vlc()
    total = n_recentes + n_thumbs + n_vlc
    if total:
        print(f"[✔] Rastros limpos: {n_recentes} recentes · {n_thumbs} miniaturas · {n_vlc} no VLC")
    return total


# ---------------------------------------------------------------------------
# Download (funcionalidade original, inalterada)
# ---------------------------------------------------------------------------
def download_from_youtube(url):
    try:
        with YoutubeDL(YDL_OPTIONS) as ydl:
            print(f"[+] Iniciando o download de: {url}")
            ydl.download([url])
            print("[✔] Download concluído.")
    except Exception as e:
        print(f"[!] Erro ao baixar {url}: {e}")


def main():
    print("Bem-vindo ao Downloader do YouTube")
    while True:
        print("\n[1] Baixar um único vídeo")
        print("[2] Baixar uma playlist")
        print("[3] Abrir acesso à pasta")
        print("[4] Fechar acesso à pasta")
        print("[5] Sair")
        choice = input("Escolha uma opção: ").strip()

        if choice == "1":
            if not ensure_vault_open():
                continue
            video_url = input("Digite a URL do vídeo do YouTube: ").strip()
            YDL_OPTIONS['noplaylist'] = True  # Força a desativação de playlists
            download_from_youtube(video_url)

        elif choice == "2":
            if not ensure_vault_open():
                continue
            playlist_url = input("Digite a URL da playlist do YouTube: ").strip()
            YDL_OPTIONS['noplaylist'] = False  # Ativa a opção de playlist
            download_from_youtube(playlist_url)

        elif choice == "3":
            if vault_unlock():
                open_file_manager()

        elif choice == "4":
            if vault_lock():
                print("[✔] Acesso fechado. A pasta sumiu do explorer.")

        elif choice == "5":
            print("Saindo do programa. Até mais!")
            break

        else:
            print("[!] Opção inválida. Tente novamente.")


def _on_sigterm(signum, frame):
    """Fecha o cofre também quando o processo recebe um 'kill'."""
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _on_sigterm)
    atexit.register(vault_lock)  # fecha sozinho em qualquer saída
    limpar_rastros(com_thumbnails=False)  # varredura leve: pega rastros que possam ter sobrado
    if vault_is_open():
        print("[!] O cofre está aberto desde antes. Use a opção [4] para fechá-lo.")
    try:
        main()
    except KeyboardInterrupt:
        print("\n[i] Interrompido.")
    finally:
        vault_lock()  # garante que o cofre nunca fique aberto esquecido
