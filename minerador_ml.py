import os
import re
import uuid
import time
import shutil
import subprocess
import requests
import pandas as pd
from datetime import datetime, timedelta
from supabase import create_client, Client
from playwright.sync_api import sync_playwright

# --- CONFIGURAÇÕES ---
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://qbnfjhfhyxhzkbpykyis.supabase.co")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "sb_publishable_rZ1pfEf_bRvs51m3tZIqlw_MMNm4cYg")
SUPABASE_BUCKET = os.getenv("SUPABASE_BUCKET", "videos-reels")
CSV_FILE = os.getenv("CSV_FILE_PATH", "agendamento_new.csv")
DURACAO_MINIMA_SEGUNDOS = 15
LIMITE_DESCRICAO = 300

# XPaths exatos da barra de afiliados do Mercado Livre
XPATH_BTN_COMPARTILHAR = "xpath=/html/body/div[1]/nav/div/div[3]/div[2]/div/button"
XPATH_BTN_COPIAR_LINK = "xpath=/html/body/div[1]/nav/div/div[3]/div[2]/div[2]/div/div/div/div/div[2]/div/div/div/div[2]/div/div/div/button"

if not SUPABASE_KEY:
    raise ValueError("❌ SUPABASE_KEY não configurada.")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)


def obter_duracao_video(caminho_video: str) -> float:
    """Retorna a duração do vídeo em segundos usando ffprobe."""
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                caminho_video
            ],
            capture_output=True,
            text=True,
            timeout=10
        )
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def upload_supabase_stream(video_url: str) -> str:
    """Baixa o vídeo completo (.m3u8 ou .mp4), estende se for <15s e envia ao Supabase."""
    nome_arquivo = f"ml_{uuid.uuid4().hex[:12]}.mp4"
    caminho_bruto = f"raw_{nome_arquivo}"
    caminho_final = f"temp_{nome_arquivo}"

    tem_ffmpeg = shutil.which("ffmpeg") is not None
    if not tem_ffmpeg:
        print("   ⚠️ AVISO: FFmpeg não encontrado no PATH! Feche e reabra o terminal/VS Code.")

    # 1. Download (HLS .m3u8 via FFmpeg ou MP4 direto via requests)
    if ".m3u8" in video_url and tem_ffmpeg:
        print(f"   📥 Baixando vídeo COMPLETO (HLS): {video_url[:65]}...")
        proc = subprocess.run(
            [
                "ffmpeg", "-y",
                "-headers", "User-Agent: Mozilla/5.0\r\n",
                "-i", video_url,
                "-c", "copy",
                "-bsf:a", "aac_adtstoasc",
                caminho_bruto
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90
        )
        if proc.returncode != 0 or not os.path.exists(caminho_bruto):
            raise Exception("Falha ao baixar stream .m3u8 com FFmpeg.")
    else:
        print(f"   📥 Baixando vídeo MP4: {video_url[:65]}...")
        headers = {"User-Agent": "Mozilla/5.0"}
        res = requests.get(video_url, headers=headers, stream=True, timeout=60)
        res.raise_for_status()
        with open(caminho_bruto, "wb") as f:
            for chunk in res.iter_content(chunk_size=16384):
                if chunk:
                    f.write(chunk)

    # 2. Verifica duração e faz loop se ainda for menor que 15s
    arquivo_para_upload = caminho_bruto
    if tem_ffmpeg:
        duracao = obter_duracao_video(caminho_bruto)
        print(f"   ⏱️ Duração capturada: {duracao:.1f}s")

        if 0 < duracao < DURACAO_MINIMA_SEGUNDOS:
            print(f"   🔄 Estendendo vídeo curto para {DURACAO_MINIMA_SEGUNDOS}s...")
            proc = subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-stream_loop", "-1",
                    "-i", caminho_bruto,
                    "-t", str(DURACAO_MINIMA_SEGUNDOS),
                    "-c:v", "libx264", "-preset", "fast",
                    "-c:a", "aac",
                    caminho_final
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            if proc.returncode == 0 and os.path.exists(caminho_final) and os.path.getsize(caminho_final) > 0:
                arquivo_para_upload = caminho_final

    # 3. Upload para o Supabase
    print(f"   ☁️ Enviando ao Supabase ({nome_arquivo})...")
    with open(arquivo_para_upload, "rb") as f:
        supabase.storage.from_(SUPABASE_BUCKET).upload(
            path=nome_arquivo,
            file=f,
            file_options={"content-type": "video/mp4"}
        )

    for arq in (caminho_bruto, caminho_final):
        if os.path.exists(arq):
            os.remove(arq)

    url_publica = supabase.storage.from_(SUPABASE_BUCKET).get_public_url(nome_arquivo)
    print(f"   ✅ Vídeo hospedado: {url_publica}")
    return url_publica


def selecionar_melhor_video_url(candidatos: list[str]) -> str | None:
    """Prioriza o melhor MP4 disponível sem descartar vídeos curtos se forem a única opção."""
    urls_limpas = []
    for raw in candidatos:
        u = raw.replace("\\u002F", "/").replace("&amp;", "&").strip()
        if not u.startswith("http") or u.startswith("blob:"):
            continue
        if "mlstatic.com" not in u and "mercadolivre" not in u:
            continue
        if u not in urls_limpas:
            urls_limpas.append(u)

    if not urls_limpas:
        return None

    termos_baixa_prioridade = ("preview", "thumb", "teaser", "sample")

    def pontuacao(url: str) -> tuple[int, int]:
        u_low = url.lower()
        eh_principal = 0 if any(t in u_low for t in termos_baixa_prioridade) else 1
        qualidade = 4 if ("1080" in u_low or "hd" in u_low) else (3 if "720" in u_low else (2 if "480" in u_low else 1))
        return (eh_principal, qualidade)

    urls_limpas.sort(key=pontuacao, reverse=True)
    return urls_limpas[0]


def formatar_descricao(texto: str, limite: int = LIMITE_DESCRICAO) -> str:
    """Limpa espaços e garante no máximo 300 caracteres sem quebrar palavras."""
    texto_limpo = " ".join(texto.split()).strip()
    if len(texto_limpo) <= limite:
        return texto_limpo
    corte = texto_limpo[: limite - 3].rsplit(" ", 1)[0]
    return corte + "..."


def obter_link_meli_la(page) -> str | None:
    """Clica no botão Compartilhar da barra de afiliados e copia o link meli.la."""
    try:
        page.evaluate("window.scrollTo(0, 0)")

        # 1. Clica no botão Compartilhar da barra de afiliados (XPath exato com fallback)
        btn_compartilhar = page.locator(XPATH_BTN_COMPARTILHAR).first
        try:
            btn_compartilhar.wait_for(state="visible", timeout=6000)
        except Exception:
            btn_compartilhar = page.locator("nav button:has-text('Compartilhar')").first
            btn_compartilhar.wait_for(state="visible", timeout=4000)

        time.sleep(0.4)
        btn_compartilhar.click()

        # 2. Aguarda o botão de copiar o link do produto aparecer no modal
        btn_copiar = page.locator(XPATH_BTN_COPIAR_LINK).first
        try:
            btn_copiar.wait_for(state="visible", timeout=6000)
            time.sleep(0.8)  # Aguarda o link meli.la ser gerado
            btn_copiar.click()
            time.sleep(0.4)
        except Exception:
            time.sleep(1.2)

        link_afiliado = None
        try:
            texto_clipboard = page.evaluate("navigator.clipboard.readText()")
            if texto_clipboard and "meli.la/" in texto_clipboard:
                link_afiliado = texto_clipboard.strip()
        except Exception:
            pass

        # Fallback: lê direto do input dentro do modal caso o clipboard não retorne
        if not link_afiliado:
            link_afiliado = page.evaluate("""() => {
                const inputs = Array.from(document.querySelectorAll('nav input, input'));
                for (const inp of inputs) {
                    if (inp.value && inp.value.includes('meli.la/')) {
                        return inp.value.trim();
                    }
                }
                return null;
            }""")

        page.keyboard.press("Escape")
        time.sleep(0.3)

        if link_afiliado and "meli.la/" in link_afiliado:
            print(f"   🎯 Link meli.la capturado: {link_afiliado}")
            return link_afiliado

        print("   ⚠️ Modal abriu, mas o link meli.la não foi encontrado.")
        return None

    except Exception as e:
        print(f"   ⚠️ Erro na barra de afiliados: {str(e).splitlines()[0]}")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return None


def extrair_dados_produto(page, url_produto: str) -> dict | None:
    """Extrai título, descrição (máx 300 chars), vídeo (.m3u8 ou .mp4) e link meli.la."""
    try:
        mp4_interceptados = []
        m3u8_interceptados = []

        def capturar_resposta(response):
            url = response.url
            if "mlstatic.com" in url or "mercadolivre" in url:
                if ".m3u8" in url:
                    m3u8_interceptados.append(url)
                elif ".mp4" in url:
                    mp4_interceptados.append(url)

        page.on("response", capturar_resposta)
        page.goto(url_produto, wait_until="domcontentloaded", timeout=20000)
        time.sleep(1.2)  # Aguarda galeria e barra de afiliados hidratarem

        # Verifica indícios de vídeo na galeria ou HTML
        conteudo = page.content()
        seletor_thumb_video = ".ui-pdp-gallery__thumbnail--video, [data-testid='video-thumbnail'], .ui-pdp-gallery__thumbnail:has(svg)"
        tem_thumb_video = page.locator(seletor_thumb_video).count() > 0
        matches_html = re.findall(r'https://[^\s"\'<>]+\.mp4[^\s"\'<>]*', conteudo)

        if not tem_thumb_video and not matches_html and not mp4_interceptados and not m3u8_interceptados:
            page.remove_listener("response", capturar_resposta)
            print("   ⏩ Pulando: anúncio sem vídeo.")
            return None

        # Se tem miniatura de vídeo, clica para carregar o stream principal (.m3u8 / .mp4)
        if tem_thumb_video:
            try:
                page.locator(seletor_thumb_video).first.click(timeout=2000)
                time.sleep(1.2)
            except Exception:
                pass

        page.remove_listener("response", capturar_resposta)

        candidatos = list(mp4_interceptados) + list(matches_html)
        for s in page.query_selector_all("video source, video"):
            src = s.get_attribute("src")
            if src:
                candidatos.append(src)

        video_url = None
        if m3u8_interceptados and shutil.which("ffmpeg"):
            # Pega o último .m3u8 carregado após clicar no play (geralmente o stream principal)
            video_url = m3u8_interceptados[-1]
        else:
            video_url = selecionar_melhor_video_url(candidatos)

        if not video_url:
            print("   ⏩ Pulando: nenhum vídeo válido encontrado.")
            return None

        # 1. Título
        titulo_elem = page.query_selector("h1.ui-pdp-title")
        if not titulo_elem:
            print("   ⏩ Pulando: título não encontrado.")
            return None
        titulo = titulo_elem.inner_text().strip()

        # 2. Descrição (máximo 300 caracteres)
        desc_elem = page.query_selector(".ui-pdp-description__content, p.ui-pdp-description__content")
        if desc_elem:
            texto_bruto = desc_elem.inner_text()
        else:
            texto_bruto = f"{titulo} com desconto especial por tempo limitado no Mercado Livre!"
        descricao = formatar_descricao(texto_bruto, limite=LIMITE_DESCRICAO)

        # 3. Link meli.la usando os XPaths exatos da barra de afiliados
        link_afiliado = obter_link_meli_la(page)
        if not link_afiliado or "meli.la" not in link_afiliado:
            print("   ⏩ Pulando: sem link meli.la.")
            return None

        return {
            "titulo": titulo,
            "descricao": descricao,
            "link_compra": link_afiliado,
            "video_url": video_url
        }
    except Exception as e:
        print(f"   ⚠️ Erro ao processar anúncio: {str(e).splitlines()[0]}")
        return None


def salvar_linha_csv(dados: dict, data_hora: str):
    """Grava exatamente as 6 colunas padrão no CSV."""
    linha = pd.DataFrame([{
        "titulo": dados["titulo"],
        "descricao": dados["descricao"],
        "link_compra": dados["link_compra"],
        "video_path": dados["supabase_url"],
        "agendamento_data_hora": data_hora,
        "status": ""
    }])

    colunas = ["titulo", "descricao", "link_compra", "video_path", "agendamento_data_hora", "status"]

    if not os.path.exists(CSV_FILE):
        linha[colunas].to_csv(CSV_FILE, index=False, encoding="utf-8")
    else:
        linha[colunas].to_csv(CSV_FILE, mode="a", header=False, index=False, encoding="utf-8")

    print(f"   💾 Salvo no CSV: [{data_hora}] {dados['titulo'][:35]}...")


def minerar_produtos(meta_qtd: int = 50, intervalo_minutos: int = 30):
    user_data_dir = os.path.join(os.getcwd(), "ml_perfil_sessao")
    produtos_salvos = 0
    titulos_existentes = set()

    proximo_dt = datetime.now() + timedelta(minutes=15)
    if os.path.exists(CSV_FILE):
        try:
            df = pd.read_csv(CSV_FILE, encoding="utf-8")
            if not df.empty:
                if "titulo" in df.columns:
                    titulos_existentes = set(df["titulo"].dropna().astype(str).str.strip())
                if "agendamento_data_hora" in df.columns:
                    horarios = df["agendamento_data_hora"].dropna().tolist()
                    if horarios:
                        ultimo = datetime.strptime(str(horarios[-1]).strip(), "%Y-%m-%d %H:%M")
                        if ultimo > datetime.now():
                            proximo_dt = ultimo + timedelta(minutes=intervalo_minutos)
        except Exception:
            pass

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=user_data_dir,
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True,
            permissions=["clipboard-read", "clipboard-write"],
        )

        page = context.pages[0] if context.pages else context.new_page()

        pagina = 1
        while produtos_salvos < meta_qtd and pagina <= 40:
            url_ofertas = (
                "https://www.mercadolivre.com.br/ofertas#nav-header"
                if pagina == 1
                else f"https://www.mercadolivre.com.br/ofertas?page={pagina}#nav-header"
            )

            print(f"\n🌐 [Página {pagina}] Buscando ofertas em {url_ofertas}...")

            try:
                page.goto(url_ofertas, wait_until="domcontentloaded", timeout=25000)
                time.sleep(1.5)

                for _ in range(3):
                    page.mouse.wheel(0, 1200)
                    time.sleep(0.3)

                elementos = page.query_selector_all("a[href]")
                urls = []
                for el in elementos:
                    href = el.get_attribute("href")
                    if href and ("produto.mercadolivre.com.br" in href or "/p/MLB" in href):
                        url_limpa = href.split("?")[0]
                        if url_limpa not in urls:
                            urls.append(url_limpa)

                print(f"📦 {len(urls)} anúncios na página. Analisando...")

                for idx, u in enumerate(urls, start=1):
                    if produtos_salvos >= meta_qtd:
                        break

                    print(f"\n🔎 [{idx}/{len(urls)}] Abrindo: {u[:65]}...")
                    dados = extrair_dados_produto(page, u)
                    if dados:
                        if dados["titulo"] in titulos_existentes:
                            print("   ⏩ Pulando: produto já está no CSV.")
                            continue

                        print(f"🎬 Capturado: {dados['titulo'][:45]}...")
                        try:
                            dados["supabase_url"] = upload_supabase_stream(dados["video_url"])

                            horario_str = proximo_dt.strftime("%Y-%m-%d %H:%M")
                            salvar_linha_csv(dados, horario_str)

                            titulos_existentes.add(dados["titulo"])
                            produtos_salvos += 1
                            proximo_dt += timedelta(minutes=intervalo_minutos)
                            print(f"⭐ Salvos: {produtos_salvos}/{meta_qtd}")
                        except Exception as up_err:
                            print(f"❌ Falha no Supabase: {up_err}")

            except Exception as err:
                print(f"⚠️ Erro na página {pagina}: {err}")

            pagina += 1

        context.close()

    print(f"\n🎉 Processo concluído! {produtos_salvos} novos produtos cadastrados no CSV.")


if __name__ == "__main__":
    minerar_produtos(meta_qtd=50, intervalo_minutos=30)