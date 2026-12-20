import os
import re
import json
import uuid
import time
import random
import shutil
import subprocess
import requests
import pandas as pd
from datetime import datetime, timedelta
from supabase import create_client, Client
from playwright.sync_api import sync_playwright
from editor_video import montar_reels_profissional

# --- CONFIGURAÇÕES DE NICHO E FILTROS ---
# Troque entre "casa_cozinha" e "tech_utilidades" conforme o foco do perfil
NICHO_ATIVO = "casa_cozinha"

NICHOS = {
    "casa_cozinha": {
        "categorias": [
            "https://www.mercadolivre.com.br/ofertas?category=MLB5726",   # Eletrodomésticos
            "https://www.mercadolivre.com.br/ofertas?category=MLB1574",   # Casa, Móveis e Decoração
            "https://www.mercadolivre.com.br/ofertas?category=MLB263532", # Ferramentas
        ],
        "bloquear_palavras": [
            "vaso sanitário", "privada", "assento sanitário", "whey", "creatina",
            "ômega", "perfume", "chinelo", "tênis", "pneu", "moto", "ração",
        ],
    },
    "tech_utilidades": {
        "categorias": [
            "https://www.mercadolivre.com.br/ofertas?category=MLB1000",  # Eletrônicos, Áudio e Vídeo
            "https://www.mercadolivre.com.br/ofertas?category=MLB1648",  # Informática
            "https://www.mercadolivre.com.br/ofertas?category=MLB1051",  # Celulares e Telefones
        ],
        "bloquear_palavras": [
            "película", "capinha", "cabo avulso", "vaso sanitário", "whey", "perfume",
        ],
    },
}

PRECO_MIN = 60.0
PRECO_MAX = 650.0
DESCONTO_MIN_PCT = 20
NOTA_MINIMA = 4.4
DURACAO_MINIMA_BRUTA = 4.0  # Descarta clipes quebrados de 1-3s
LIMITE_DESCRICAO = 240
HORARIOS_POSTAGEM = [(11, 30), (18, 15), (20, 45)]  # 3 posts/dia em janela comercial

CSV_FILE = os.getenv("CSV_FILE_PATH", "agendamento.csv")
COLUNAS_CSV = [
    "titulo", "descricao", "preco_de", "preco_por", "desconto_pct",
    "link_compra", "video_path", "agendamento_data_hora", "status",
]

# XPaths da barra de afiliados do Mercado Livre
XPATH_BTN_COMPARTILHAR = "xpath=/html/body/div[1]/nav/div/div[3]/div[2]/div/button"
XPATH_BTN_COPIAR_LINK = "xpath=/html/body/div[1]/nav/div/div[3]/div[2]/div[2]/div/div/div/div/div[2]/div/div/div/div[2]/div/div/div/button"


def carregar_credenciais_supabase() -> tuple[str, str, str]:
    cfg = {}
    if os.path.exists("config.json"):
        try:
            with open("config.json", "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            pass

    # Prioriza variáveis de ambiente -> config.json -> fallback local do projeto
    url = (
        os.getenv("SUPABASE_URL")
        or cfg.get("SUPABASE_URL")
        or cfg.get("supabase_url")
        or "https://qbnfjhfhyxhzkbpykyis.supabase.co"
    )
    key = (
        os.getenv("SUPABASE_KEY")
        or cfg.get("SUPABASE_KEY")
        or cfg.get("supabase_key")
        or "sb_publishable_rZ1pfEf_bRvs51m3tZIqlw_MMNm4cYg"
    )
    bucket = (
        os.getenv("SUPABASE_BUCKET")
        or cfg.get("SUPABASE_BUCKET")
        or cfg.get("supabase_bucket")
        or "videos-reels"
    )
    return url, key, bucket


SUPABASE_URL, SUPABASE_KEY, SUPABASE_BUCKET = carregar_credenciais_supabase()
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)


def obter_duracao_video(caminho_video: str) -> float:
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                caminho_video,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def proximo_slot_comercial(dt_ref: datetime) -> datetime:
    """Retorna o próximo horário comercial (11:30, 18:15 ou 20:45) com variação de ±10 min."""
    limite = dt_ref + timedelta(minutes=25)
    dia = limite.date()

    for _ in range(3):
        for hora, minuto in HORARIOS_POSTAGEM:
            candidato = datetime(dia.year, dia.month, dia.day, hora, minuto)
            if candidato > limite:
                jitter = random.randint(-10, 10)
                return candidato + timedelta(minutes=jitter)
        dia += timedelta(days=1)

    return dt_ref + timedelta(hours=6)


def baixar_editar_e_subir(dados: dict) -> str:
    """Baixa o review, aplica edição profissional (overlay + TTS) e envia ao Supabase."""
    uid = uuid.uuid4().hex[:12]
    nome_final = f"ml_{uid}.mp4"
    caminho_bruto = f"raw_{nome_final}"
    caminho_editado = f"edit_{nome_final}"
    video_url = dados["video_url"]

    if shutil.which("ffmpeg") is None:
        raise RuntimeError("❌ FFmpeg não encontrado no PATH.")

    try:
        if ".m3u8" in video_url:
            print("   📥 Baixando stream HLS...")
            proc = subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-headers", "User-Agent: Mozilla/5.0\r\n",
                    "-i", video_url,
                    "-c", "copy",
                    "-bsf:a", "aac_adtstoasc",
                    caminho_bruto,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=90,
            )
            if proc.returncode != 0 or not os.path.exists(caminho_bruto):
                raise RuntimeError("Falha ao baixar stream .m3u8.")
        else:
            print("   📥 Baixando MP4...")
            res = requests.get(video_url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=60)
            res.raise_for_status()
            with open(caminho_bruto, "wb") as f:
                for chunk in res.iter_content(chunk_size=16384):
                    if chunk:
                        f.write(chunk)

        duracao = obter_duracao_video(caminho_bruto)
        print(f"   ⏱️ Duração bruta: {duracao:.1f}s")
        if duracao < DURACAO_MINIMA_BRUTA:
            raise ValueError(f"Vídeo curto demais ({duracao:.1f}s).")

        print("   🎬 Editando Reels (9:16 + preço na tela + narração)...")
        montar_reels_profissional(
            video_entrada=caminho_bruto,
            video_saida=caminho_editado,
            titulo=dados["titulo"],
            preco_de=dados["preco_de"],
            preco_por=dados["preco_por"],
            desconto_pct=dados["desconto_pct"],
        )

        print(f"   ☁️ Enviando ao Supabase ({nome_final})...")
        with open(caminho_editado, "rb") as f:
            supabase.storage.from_(SUPABASE_BUCKET).upload(
                path=nome_final,
                file=f,
                file_options={"content-type": "video/mp4"},
            )

        url_publica = supabase.storage.from_(SUPABASE_BUCKET).get_public_url(nome_final)
        print(f"   ✅ Hospedado: {url_publica}")
        return url_publica

    finally:
        for arq in (caminho_bruto, caminho_editado):
            if os.path.exists(arq):
                os.remove(arq)


def selecionar_melhor_video_url(candidatos: list[str]) -> str | None:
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

    termos_baixa = ("preview", "thumb", "teaser", "sample")

    def pontuacao(url: str) -> tuple[int, int]:
        u_low = url.lower()
        eh_principal = 0 if any(t in u_low for t in termos_baixa) else 1
        qualidade = 4 if ("1080" in u_low or "hd" in u_low) else (3 if "720" in u_low else 1)
        return (eh_principal, qualidade)

    urls_limpas.sort(key=pontuacao, reverse=True)
    return urls_limpas[0]


def formatar_descricao(texto: str, limite: int = LIMITE_DESCRICAO) -> str:
    texto_limpo = " ".join(texto.split()).strip()
    if len(texto_limpo) <= limite:
        return texto_limpo
    return texto_limpo[: limite - 3].rsplit(" ", 1)[0] + "..."


def extrair_precos_e_nota(page) -> dict:
    """Extrai preço original, preço atual, desconto e avaliação diretamente do DOM do ML."""
    return page.evaluate(r"""() => {
        const lerValor = (container) => {
            if (!container) return null;
            const frac = container.querySelector('.andes-money-amount__fraction');
            if (!frac) return null;
            const cents = container.querySelector('.andes-money-amount__cents');
            const numStr = frac.innerText.replace(/\./g, '').trim() + (cents ? '.' + cents.innerText.trim() : '');
            const num = parseFloat(numStr);
            const fmt = 'R$ ' + frac.innerText.trim() + (cents ? ',' + cents.innerText.trim() : '');
            return isNaN(num) ? null : { num, fmt };
        };

        const atual = lerValor(
            document.querySelector('.ui-pdp-price__second-line .andes-money-amount') ||
            document.querySelector('.ui-pdp-price__main-container .andes-money-amount:not(s)')
        );
        const original = lerValor(
            document.querySelector('.ui-pdp-price__original-value, s.andes-money-amount')
        );

        let descPct = 0;
        let descTexto = '';
        const descEl = document.querySelector(
            '.ui-pdp-price__second-line__label .andes-money-amount__discount, .andes-money-amount__discount'
        );
        if (descEl) {
            descTexto = descEl.innerText.trim();
            const m = descTexto.match(/(\d+)/);
            if (m) descPct = parseInt(m[1], 10);
        } else if (atual && original && original.num > atual.num) {
            descPct = Math.round(((original.num - atual.num) / original.num) * 100);
            descTexto = descPct + '% OFF';
        }

        let nota = 5.0;
        const notaEl = document.querySelector('.ui-pdp-review__rating');
        if (notaEl) {
            const n = parseFloat(notaEl.innerText.replace(',', '.').trim());
            if (!isNaN(n)) nota = n;
        }

        return {
            preco_por_num: atual ? atual.num : 0,
            preco_por: atual ? atual.fmt : '',
            preco_de: original ? original.fmt : '',
            desconto_num: descPct,
            desconto_pct: descTexto,
            nota: nota
        };
    }""")


def obter_link_meli_la(page) -> str | None:
    try:
        page.evaluate("window.scrollTo(0, 0)")

        btn_compartilhar = page.locator(XPATH_BTN_COMPARTILHAR).first
        try:
            btn_compartilhar.wait_for(state="visible", timeout=6000)
        except Exception:
            btn_compartilhar = page.locator("nav button:has-text('Compartilhar')").first
            btn_compartilhar.wait_for(state="visible", timeout=4000)

        time.sleep(0.4)
        btn_compartilhar.click()

        btn_copiar = page.locator(XPATH_BTN_COPIAR_LINK).first
        try:
            btn_copiar.wait_for(state="visible", timeout=6000)
            time.sleep(0.8)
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

        if not link_afiliado:
            link_afiliado = page.evaluate("""() => {
                const inputs = Array.from(document.querySelectorAll('nav input, input'));
                for (const inp of inputs) {
                    if (inp.value && inp.value.includes('meli.la/')) return inp.value.trim();
                }
                return null;
            }""")

        page.keyboard.press("Escape")
        time.sleep(0.3)

        if link_afiliado and "meli.la/" in link_afiliado:
            print(f"   🎯 Link meli.la: {link_afiliado}")
            return link_afiliado

        return None
    except Exception as e:
        print(f"   ⚠️ Erro na barra de afiliados: {str(e).splitlines()[0]}")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return None


def extrair_dados_produto(page, url_produto: str, palavras_bloqueadas: list[str]) -> dict | None:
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
        time.sleep(1.2)

        titulo_elem = page.query_selector("h1.ui-pdp-title")
        if not titulo_elem:
            page.remove_listener("response", capturar_resposta)
            return None
        titulo = titulo_elem.inner_text().strip()
        titulo_low = titulo.lower()

        if any(p in titulo_low for p in palavras_bloqueadas):
            page.remove_listener("response", capturar_resposta)
            print(f"   ⏩ Fora do nicho: {titulo[:40]}")
            return None

        info_preco = extrair_precos_e_nota(page)
        preco_num = info_preco["preco_por_num"]
        desc_num = info_preco["desconto_num"]
        nota = info_preco["nota"]

        if not (PRECO_MIN <= preco_num <= PRECO_MAX):
            page.remove_listener("response", capturar_resposta)
            print(f"   ⏩ Preço fora da faixa (R$ {preco_num:.2f}).")
            return None

        if desc_num < DESCONTO_MIN_PCT:
            page.remove_listener("response", capturar_resposta)
            print(f"   ⏩ Desconto baixo ({desc_num}% < {DESCONTO_MIN_PCT}%).")
            return None

        if nota < NOTA_MINIMA:
            page.remove_listener("response", capturar_resposta)
            print(f"   ⏩ Nota baixa ({nota}).")
            return None

        conteudo = page.content()
        seletor_thumb = ".ui-pdp-gallery__thumbnail--video, [data-testid='video-thumbnail'], .ui-pdp-gallery__thumbnail:has(svg)"
        tem_thumb = page.locator(seletor_thumb).count() > 0
        matches_html = re.findall(r'https://[^\s"\'<>]+\.mp4[^\s"\'<>]*', conteudo)

        if not tem_thumb and not matches_html and not mp4_interceptados and not m3u8_interceptados:
            page.remove_listener("response", capturar_resposta)
            print("   ⏩ Sem vídeo.")
            return None

        if tem_thumb:
            try:
                page.locator(seletor_thumb).first.click(timeout=2000)
                time.sleep(1.2)
            except Exception:
                pass

        page.remove_listener("response", capturar_resposta)

        candidatos = list(mp4_interceptados) + list(matches_html)
        for s in page.query_selector_all("video source, video"):
            src = s.get_attribute("src")
            if src:
                candidatos.append(src)

        video_url = m3u8_interceptados[-1] if m3u8_interceptados else selecionar_melhor_video_url(candidatos)
        if not video_url:
            print("   ⏩ Nenhum vídeo válido encontrado.")
            return None

        desc_elem = page.query_selector(".ui-pdp-description__content, p.ui-pdp-description__content")
        texto_bruto = desc_elem.inner_text() if desc_elem else f"{titulo} com desconto especial no Mercado Livre."
        descricao = formatar_descricao(texto_bruto)

        link_afiliado = obter_link_meli_la(page)
        if not link_afiliado:
            print("   ⏩ Sem link meli.la.")
            return None

        return {
            "titulo": titulo,
            "descricao": descricao,
            "preco_de": info_preco["preco_de"],
            "preco_por": info_preco["preco_por"],
            "desconto_pct": info_preco["desconto_pct"],
            "link_compra": link_afiliado,
            "video_url": video_url,
        }
    except Exception as e:
        print(f"   ⚠️ Erro no anúncio: {str(e).splitlines()[0]}")
        return None


def salvar_linha_csv(dados: dict, data_hora: str):
    """Salva no agendamento.csv compatibilizando automaticamente colunas antigas e novas."""
    nova_linha = pd.DataFrame([{
        "titulo": dados["titulo"],
        "descricao": dados["descricao"],
        "preco_de": dados["preco_de"],
        "preco_por": dados["preco_por"],
        "desconto_pct": dados["desconto_pct"],
        "link_compra": dados["link_compra"],
        "video_path": dados["supabase_url"],
        "agendamento_data_hora": data_hora,
        "status": "",
    }])

    if os.path.exists(CSV_FILE):
        df = pd.read_csv(CSV_FILE, encoding="utf-8", dtype={"status": str})
        for col in COLUNAS_CSV:
            if col not in df.columns:
                df[col] = ""
        df = pd.concat([df, nova_linha], ignore_index=True)
    else:
        df = nova_linha

    df[COLUNAS_CSV].to_csv(CSV_FILE, index=False, encoding="utf-8")
    print(f"   💾 Salvo no CSV: [{data_hora}] {dados['titulo'][:35]}... ({dados['preco_por']})")


def minerar_produtos(meta_qtd: int = 15):
    """Minera 15 produtos filtrados (= 5 dias de fila a 3 posts/dia)."""
    config_nicho = NICHOS[NICHO_ATIVO]
    user_data_dir = os.path.join(os.getcwd(), "ml_perfil_sessao")
    produtos_salvos = 0
    titulos_existentes = set()

    dt_referencia = datetime.now()
    if os.path.exists(CSV_FILE):
        try:
            df = pd.read_csv(CSV_FILE, encoding="utf-8")
            if not df.empty:
                if "titulo" in df.columns:
                    titulos_existentes = set(df["titulo"].dropna().astype(str).str.strip())
                if "agendamento_data_hora" in df.columns:
                    horarios = df["agendamento_data_hora"].dropna().tolist()
                    if horarios:
                        ultimo = datetime.strptime(str(horarios[-1]).strip()[:16], "%Y-%m-%d %H:%M")
                        if ultimo > dt_referencia:
                            dt_referencia = ultimo
        except Exception:
            pass

    proximo_dt = proximo_slot_comercial(dt_referencia)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=user_data_dir,
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            no_viewport=True,
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = context.pages[0] if context.pages else context.new_page()

        for url_cat in config_nicho["categorias"]:
            if produtos_salvos >= meta_qtd:
                break

            for pagina in range(1, 6):
                if produtos_salvos >= meta_qtd:
                    break

                url_ofertas = url_cat if pagina == 1 else f"{url_cat}&page={pagina}"
                print(f"\n🌐 [{NICHO_ATIVO} | Pág {pagina}] {url_ofertas}")

                try:
                    page.goto(url_ofertas, wait_until="domcontentloaded", timeout=25000)
                    time.sleep(1.5)
                    for _ in range(3):
                        page.mouse.wheel(0, 1200)
                        time.sleep(0.3)

                    urls = []
                    for el in page.query_selector_all("a[href]"):
                        href = el.get_attribute("href")
                        if href and ("produto.mercadolivre.com.br" in href or "/p/MLB" in href):
                            url_limpa = href.split("?")[0]
                            if url_limpa not in urls:
                                urls.append(url_limpa)

                    print(f"📦 {len(urls)} anúncios encontrados.")

                    for idx, u in enumerate(urls, start=1):
                        if produtos_salvos >= meta_qtd:
                            break

                        print(f"\n🔎 [{idx}/{len(urls)}] {u[:65]}...")
                        dados = extrair_dados_produto(page, u, config_nicho["bloquear_palavras"])
                        if not dados:
                            continue

                        if dados["titulo"] in titulos_existentes:
                            print("   ⏩ Já está no CSV.")
                            continue

                        try:
                            dados["supabase_url"] = baixar_editar_e_subir(dados)
                            horario_str = proximo_dt.strftime("%Y-%m-%d %H:%M")
                            salvar_linha_csv(dados, horario_str)

                            titulos_existentes.add(dados["titulo"])
                            produtos_salvos += 1
                            proximo_dt = proximo_slot_comercial(proximo_dt)
                            print(f"⭐ Salvos: {produtos_salvos}/{meta_qtd}")
                        except Exception as err:
                            print(f"   ❌ Pulado no processamento: {err}")

                except Exception as err:
                    print(f"⚠️ Erro na página {pagina}: {err}")

        context.close()

    print(f"\n🎉 Concluído! {produtos_salvos} Reels editados e agendados em {CSV_FILE}.")


if __name__ == "__main__":
    minerar_produtos(meta_qtd=15)
