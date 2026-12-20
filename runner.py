import os
import sys
import random
import datetime
import urllib.request
import pandas as pd
from meta_api import MetaPublisher
from supabase_storage import SupabaseUploader
from youtube_uploader import YouTubeShortsPublisher

CSV_FILE = os.getenv("CSV_FILE_PATH", "agendamento.csv")
BRASILIA_TZ = datetime.timezone(datetime.timedelta(hours=-3))
MAX_POSTS_POR_EXECUCAO = 1  # Evita rajadas que acionam filtro anti-spam

GANCHOS_COPY = [
    "Olha o preço que apareceu hoje 👇",
    "Achado real com queda de preço no Mercado Livre 🔥",
    "Esse item entrou em oferta relâmpago agora ⚡",
    "Se você estava esperando baixar o preço, a hora é agora 👇",
]

CTAS_INSTAGRAM = [
    "💬 Quer o link oficial com desconto? Comente QUERO que eu envio no seu Direct!",
    "📩 Comente LINK aqui embaixo que te mando a oferta direto na DM (ou acesse o link na Bio)!",
    "👇 Comente EU QUERO para receber o link do Mercado Livre no seu Direct agora!",
]


def _limpar_campo(valor) -> str:
    txt = str(valor).strip()
    return "" if txt.lower() in ("nan", "none") else txt


def montar_bloco_preco(row) -> str:
    preco_de = _limpar_campo(row.get("preco_de", ""))
    preco_por = _limpar_campo(row.get("preco_por", ""))
    desconto = _limpar_campo(row.get("desconto_pct", ""))

    if preco_por:
        linha = f"🏷️ De {preco_de} por {preco_por}" if preco_de else f"💰 Por {preco_por}"
        if desconto:
            linha += f" ({desconto})"
        return f"\n\n{linha}"
    return ""


def montar_textos(row) -> tuple[str, str, str, str]:
    titulo = _limpar_campo(row.get("titulo", ""))
    descricao = _limpar_campo(row.get("descricao", ""))
    link_compra = _limpar_campo(row.get("link_compra", ""))

    gancho = random.choice(GANCHOS_COPY)
    bloco_preco = montar_bloco_preco(row)
    hashtags = "#achadinhos #ofertas #mercadolivre #promocao #desconto"

    # 1. Instagram: SEM URL na legenda (força comentário -> sobe alcance + DM clicável)
    cta_ig = random.choice(CTAS_INSTAGRAM)
    caption_ig = (
        f"{gancho}\n\n"
        f"✨ {titulo}{bloco_preco}\n\n"
        f"{descricao[:180]}\n\n"
        f"{cta_ig}\n\n"
        f"⚠️ Preços e estoques mudam rápido no Mercado Livre.\n\n{hashtags}"
    )

    # 2. Facebook Reels: SEM URL na legenda + URL no 1º comentário
    caption_fb = (
        f"{gancho}\n\n"
        f"✨ {titulo}{bloco_preco}\n\n"
        f"🔗 O link oficial com desconto está no PRIMEIRO COMENTÁRIO 👇\n\n"
        f"Salve esse vídeo para não perder! {hashtags}"
    )

    comentario_fb = ""
    if link_compra:
        comentario_fb = (
            f"🛒 Link oficial no Mercado Livre: {link_compra}\n\n"
            f"⚠️ Atenção: o preço promocional pode mudar a qualquer momento."
        )

    # 3. YouTube Shorts: CTA direcionando para a bio do canal
    caption_yt = (
        f"{titulo}{bloco_preco}\n\n"
        f"{descricao[:220]}\n\n"
        f"🔗 Ofertas atualizadas no link do perfil do canal."
    )

    return caption_ig, caption_fb, comentario_fb, caption_yt


def run():
    ig_id = os.getenv("IG_ID")
    token = os.getenv("META_TOKEN") or os.getenv("TOKEN")
    fb_page_id = os.getenv("FB_PAGE_ID")
    fb_page_token = os.getenv("FB_PAGE_TOKEN")
    supa_url = os.getenv("SUPABASE_URL")
    supa_key = os.getenv("SUPABASE_KEY")
    supa_bucket = os.getenv("SUPABASE_BUCKET", "videos-reels")

    if not ig_id or not token:
        print("❌ Erro: IG_ID ou META_TOKEN não configurados.")
        sys.exit(1)

    if not os.path.exists(CSV_FILE):
        print(f"⚠️ Arquivo CSV '{CSV_FILE}' não encontrado.")
        return

    try:
        df = pd.read_csv(CSV_FILE, skipinitialspace=True, dtype={"status": str})
    except Exception:
        df = pd.read_csv(CSV_FILE, skipinitialspace=True, engine="python", dtype={"status": str})

    if "status" not in df.columns:
        df["status"] = ""
    df["status"] = df["status"].fillna("").astype(object)

    publisher = MetaPublisher(
        instagram_account_id=ig_id,
        access_token=token,
        facebook_page_id=fb_page_id,
        facebook_page_token=fb_page_token,
    )
    uploader = SupabaseUploader(supa_url, supa_key, bucket_name=supa_bucket) if (supa_url and supa_key) else None

    yt_publisher = None
    try:
        yt_publisher = YouTubeShortsPublisher()
    except Exception as yt_init_err:
        print(f"⚠️ YouTube desabilitado nesta execução: {yt_init_err}")

    agora = datetime.datetime.now(BRASILIA_TZ)
    posts_nesta_execucao = 0
    houve_postagem = False

    print(f"🔍 Verificando {CSV_FILE} ({agora.strftime('%Y-%m-%d %H:%M:%S')})...")

    for line_num, (idx, row) in enumerate(df.iterrows(), start=1):
        if posts_nesta_execucao >= MAX_POSTS_POR_EXECUCAO:
            print(f"🛑 Limite de {MAX_POSTS_POR_EXECUCAO} post por execução atingido.")
            break

        status = _limpar_campo(row.get("status", "")).upper()
        if status in ["CONCLUIDO", "CONCLUÍDO"]:
            continue

        agendamento_str = _limpar_campo(row.get("agendamento_data_hora", ""))
        data_agendada = None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                data_agendada = datetime.datetime.strptime(agendamento_str, fmt).replace(tzinfo=BRASILIA_TZ)
                break
            except ValueError:
                continue

        if not data_agendada:
            print(f"⚠️ Data inválida na linha {line_num} ('{agendamento_str}').")
            continue

        if agora >= data_agendada:
            video_input = _limpar_campo(row.get("video_path", ""))
            titulo = _limpar_campo(row.get("titulo", ""))
            link_compra = _limpar_campo(row.get("link_compra", ""))
            caption_ig, caption_fb, comentario_fb, caption_yt = montar_textos(row)

            print(f"🚀 Publicando linha {line_num} (Agendado: {agendamento_str})...")

            try:
                caminho_local_yt = None
                if video_input.startswith(("http://", "https://")):
                    video_url = video_input
                    if yt_publisher:
                        caminho_temp = f"temp_video_{idx}.mp4"
                        urllib.request.urlretrieve(video_url, caminho_temp)
                        caminho_local_yt = caminho_temp
                else:
                    if not os.path.exists(video_input) or not uploader:
                        raise FileNotFoundError(f"Vídeo local inválido ou Supabase não configurado: {video_input}")
                    caminho_local_yt = video_input
                    video_url = uploader.upload_local_video(video_input)

                res = publisher.publicar_reels(
                    video_url=video_url,
                    caption_ig=caption_ig,
                    caption_fb=caption_fb,
                    comentario_fb=comentario_fb,
                )
                print(f"✅ Meta OK! IG: {res.get('instagram')} | FB: {res.get('facebook')}")

                if yt_publisher and caminho_local_yt and os.path.exists(caminho_local_yt):
                    yt_publisher.postar_shorts(
                        caminho_video_local=caminho_local_yt,
                        titulo=titulo or "Achado do Dia",
                        descricao=caption_yt,
                        link_compra=link_compra,
                        logger=print,
                    )
                    if caminho_local_yt.startswith("temp_video_") and os.path.exists(caminho_local_yt):
                        os.remove(caminho_local_yt)

                df.at[idx, "status"] = "CONCLUIDO"
                houve_postagem = True
                posts_nesta_execucao += 1

            except Exception as e:
                print(f"❌ Erro ao publicar linha {line_num}: {e}")
        else:
            diferenca_min = int((data_agendada - agora).total_seconds() / 60)
            print(f"⏳ Linha {line_num}: faltam {diferenca_min} min.")

    if houve_postagem:
        df.to_csv(CSV_FILE, index=False)
        print(f"💾 {CSV_FILE} salvo com sucesso.")
    else:
        print("ℹ️ Nenhuma postagem pendente agora.")


if __name__ == "__main__":
    run()
