import os
import re
import uuid
import time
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

if not SUPABASE_KEY:
    raise ValueError("❌ SUPABASE_KEY não configurada.")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)


def upload_supabase_stream(video_url: str) -> str:
    """Baixa o vídeo MP4 e envia para o bucket do Supabase."""
    nome_arquivo = f"ml_{uuid.uuid4().hex[:12]}.mp4"
    caminho_temp = f"temp_{nome_arquivo}"

    print(f"   📥 Baixando vídeo: {video_url[:65]}...")
    headers = {"User-Agent": "Mozilla/5.0"}
    res = requests.get(video_url, headers=headers, stream=True, timeout=60)
    
    with open(caminho_temp, "wb") as f:
        for chunk in res.iter_content(chunk_size=8192):
            if chunk:
                f.write(chunk)

    print(f"   ☁️ Enviando ao Supabase Bucket '{SUPABASE_BUCKET}' ({nome_arquivo})...")
    with open(caminho_temp, "rb") as f:
        supabase.storage.from_(SUPABASE_BUCKET).upload(
            path=nome_arquivo,
            file=f,
            file_options={"content-type": "video/mp4"}
        )

    if os.path.exists(caminho_temp):
        os.remove(caminho_temp)

    url_publica = supabase.storage.from_(SUPABASE_BUCKET).get_public_url(nome_arquivo)
    print(f"   ✅ Vídeo hospedado: {url_publica}")
    return url_publica


def obter_link_meli_la(page) -> str | None:
    """Clica no botão Compartilhar e copia o link meli.la usando o botão de cópia do modal."""
    try:
        # 1. Garante o topo da página para a barra nav ficar ativa
        page.evaluate("window.scrollTo(0, 0)")
        time.sleep(1)

        # 2. Clica no botão Compartilhar da barra nav
        btn_compartilhar = page.locator("nav button:has-text('Compartilhar'), nav a:has-text('Compartilhar')").first
        if not btn_compartilhar.is_visible():
            btn_compartilhar = page.wait_for_selector("text=Compartilhar", timeout=5000)

        btn_compartilhar.click()
        print("   👉 Botão 'Compartilhar' clicado. Aguardando modal...")

        # 3. Aguarda o cabeçalho do modal dentro do nav
        page.wait_for_selector("text=Gerar link / ID de produto", timeout=8000)
        time.sleep(1.2)  # Tempo para a API do ML carregar o link no campo

        link_afiliado = None

        # Estratégia 1: Clicar no ícone de copiar fornecido e ler a área de transferência
        xpath_botao_copiar = "xpath=/html/body/div[1]/nav/div/div[3]/div[2]/div[2]/div/div/div/div/div[2]/div/div/div/div[2]/div/div/div"
        try:
            btn_copiar = page.locator(xpath_botao_copiar).first
            if btn_copiar.is_visible():
                btn_copiar.click()
                time.sleep(0.5)
                texto_clipboard = page.evaluate("navigator.clipboard.readText()")
                if texto_clipboard and "meli.la/" in texto_clipboard:
                    link_afiliado = texto_clipboard.strip()
        except Exception:
            pass

        # Estratégia 2: Ler diretamente os inputs dentro do nav caso o clipboard falhe
        if not link_afiliado:
            link_afiliado = page.evaluate("""() => {
                const inputs = Array.from(document.querySelectorAll('nav input'));
                for (const inp of inputs) {
                    if (inp.value && inp.value.includes('meli.la/')) {
                        return inp.value.trim();
                    }
                }
                return null;
            }""")

        # 4. Fecha o modal apertando Escape
        page.keyboard.press("Escape")
        time.sleep(0.4)

        if link_afiliado and "meli.la/" in link_afiliado:
            print(f"   🎯 Link de afiliado capturado: {link_afiliado}")
            return link_afiliado

        print("   ⚠️ Modal abriu, mas o link meli.la não foi obtido.")
        return None

    except Exception as e:
        print(f"   ⚠️ Erro ao capturar link de afiliado: {e}")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return None


def extrair_dados_produto(page, url_produto: str) -> dict | None:
    """Inspeciona a página, extrai título, descrição limpa, vídeo MP4 e link meli.la."""
    try:
        page.goto(url_produto, wait_until="domcontentloaded", timeout=25000)
        time.sleep(1.2)

        # 1. Título
        titulo_elem = page.query_selector("h1.ui-pdp-title")
        if not titulo_elem:
            return None
        titulo = titulo_elem.inner_text().strip()

        # 2. Descrição (em linha única e limitada estritamente abaixo de 900 caracteres)
        desc_elem = page.query_selector(".ui-pdp-description__content, p.ui-pdp-description__content")
        if desc_elem:
            texto_bruto = " ".join(desc_elem.inner_text().split())
        else:
            texto_bruto = f"{titulo} com o melhor preço e desconto exclusivo por tempo limitado no Mercado Livre."

        # Garante limite máximo de 890 caracteres (para somar reticências e ficar < 900)
        limite_max = 890
        if len(texto_bruto) > limite_max:
            # Corta no último espaço antes do limite para não partir palavras
            descricao = texto_bruto[:limite_max].rsplit(" ", 1)[0] + "..."
        else:
            descricao = texto_bruto

        # 3. Vídeo MP4 (ignora blob:)
        video_url = None
        conteudo = page.content()
        matches = re.findall(r'https://[^\s"\'<>]+\.mp4[^\s"\'<>]*', conteudo)
        for m in matches:
            if "mlstatic.com" in m or "mercadolivre" in m:
                video_url = m.replace("\\u002F", "/").replace("&amp;", "&")
                break

        if not video_url:
            sources = page.query_selector_all("video source, video")
            for s in sources:
                src = s.get_attribute("src")
                if src and src.startswith("http") and not src.startswith("blob:"):
                    video_url = src
                    break

        if not video_url:
            return None  # Descarta sem perder tempo

        # 4. Link meli.la oficial
        link_afiliado = obter_link_meli_la(page)
        if not link_afiliado or "meli.la" not in link_afiliado:
            print("   ⏩ Sem link meli.la no modal. Ignorando...")
            return None

        return {
            "titulo": titulo,
            "descricao": descricao,
            "link_compra": link_afiliado,
            "video_url": video_url
        }
    except Exception as e:
        print(f"   ⚠️ Erro ao analisar item: {e}")
        return None


def salvar_linha_csv(dados: dict, data_hora: str):
    """Grava exatamente as 6 colunas padrão no agendamento.csv."""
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

    print(f"   💾 Linha salva no CSV: [{data_hora}] {dados['titulo'][:30]}...")


def minerar_produtos(meta_qtd: int = 50, intervalo_minutos: int = 30):
    user_data_dir = os.path.join(os.getcwd(), "ml_perfil_sessao")
    produtos_salvos = 0

    # Pega o último horário agendado no CSV para continuar
    proximo_dt = datetime.now() + timedelta(minutes=15)
    if os.path.exists(CSV_FILE):
        try:
            df = pd.read_csv(CSV_FILE, encoding="utf-8")
            if not df.empty and "agendamento_data_hora" in df.columns:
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
            permissions=["clipboard-read", "clipboard-write"],  # Permite ler o link copiado
        )
        page = context.pages[0] if context.pages else context.new_page()

        pagina = 1
        while produtos_salvos < meta_qtd and pagina <= 25:
            url_ofertas = f"https://www.mercadolivre.com.br/ofertas?page={pagina}&promotion_type=lightning"
            print(f"\n🌐 [Página {pagina}] Buscando ofertas relâmpago...")
            
            try:
                page.goto(url_ofertas, wait_until="domcontentloaded", timeout=30000)
                time.sleep(1.5)

                for _ in range(3):
                    page.mouse.wheel(0, 800)
                    time.sleep(0.4)

                elementos = page.query_selector_all("a[href]")
                urls = []
                for el in elementos:
                    href = el.get_attribute("href")
                    if href and ("produto.mercadolivre.com.br" in href or "/p/MLB" in href):
                        url_limpa = href.split("?")[0]
                        if url_limpa not in urls:
                            urls.append(url_limpa)

                print(f"📦 {len(urls)} anúncios encontrados. Verificando...")

                for u in urls:
                    if produtos_salvos >= meta_qtd:
                        break

                    dados = extrair_dados_produto(page, u)
                    if dados:
                        print(f"🎯 Vídeo e Link meli.la OK: {dados['titulo'][:35]}...")
                        try:
                            # 1. Upload Supabase
                            dados["supabase_url"] = upload_supabase_stream(dados["video_url"])
                            
                            # 2. Salva no CSV
                            horario_str = proximo_dt.strftime("%Y-%m-%d %H:%M")
                            salvar_linha_csv(dados, horario_str)

                            produtos_salvos += 1
                            proximo_dt += timedelta(minutes=intervalo_minutos)
                            print(f"⭐ Salvos com sucesso: {produtos_salvos}/{meta_qtd}")
                        except Exception as up_err:
                            print(f"❌ Falha no Supabase: {up_err}")

            except Exception as err:
                print(f"⚠️ Erro na página {pagina}: {err}")

            pagina += 1

        context.close()

    print(f"\n🎉 Processo concluído! {produtos_salvos} novos produtos cadastrados no CSV.")


if __name__ == "__main__":
    minerar_produtos(meta_qtd=50, intervalo_minutos=30)