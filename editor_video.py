import os
import re
import sys
import textwrap
import subprocess
from PIL import Image, ImageDraw, ImageFont


def carregar_fonte(tamanho: int):
    candidatos = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/calibrib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for path in candidatos:
        if os.path.exists(path):
            return ImageFont.truetype(path, tamanho)
    return ImageFont.load_default()


def obter_duracao_midia(caminho: str) -> float:
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                caminho,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return float(res.stdout.strip())
    except Exception:
        return 10.0


def gerar_overlay_png(
    caminho_png: str,
    gancho: str,
    preco_de: str = "",
    preco_por: str = "",
    desconto_pct: str = "",
):
    """Cria overlay 1080x1920 transparente com tarja de gancho (topo) e selo de preço (base)."""
    W, H = 1080, 1920
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    fonte_topo = carregar_fonte(54)
    fonte_preco = carregar_fonte(74)
    fonte_sub = carregar_fonte(38)
    fonte_cta = carregar_fonte(40)

    # --- TARJA SUPERIOR (GANCHO) ---
    linhas_topo = textwrap.wrap(gancho.upper(), width=24)[:2]
    box_h = 56 + len(linhas_topo) * 70
    draw.rounded_rectangle([(60, 160), (W - 60, 160 + box_h)], radius=28, fill=(255, 224, 0, 245))
    y = 188
    for linha in linhas_topo:
        bbox = draw.textbbox((0, 0), linha, font=fonte_topo)
        tw = bbox[2] - bbox[0]
        draw.text(((W - tw) / 2, y), linha, font=fonte_topo, fill=(15, 15, 15, 255))
        y += 70

    # --- CARD INFERIOR (PREÇO + CTA) ---
    card_top = 1350
    card_bottom = 1650
    draw.rounded_rectangle([(70, card_top), (W - 70, card_bottom)], radius=32, fill=(15, 18, 25, 230))

    if preco_por:
        partes_sub = []
        if preco_de:
            partes_sub.append(f"De {preco_de}")
        if desconto_pct:
            partes_sub.append(desconto_pct)
        sub = "  •  ".join(partes_sub)

        if sub:
            bbox = draw.textbbox((0, 0), sub, font=fonte_sub)
            draw.text(
                ((W - (bbox[2] - bbox[0])) / 2, card_top + 28),
                sub,
                font=fonte_sub,
                fill=(205, 210, 220, 255),
            )

        txt_por = f"HOJE: {preco_por}"
        bbox = draw.textbbox((0, 0), txt_por, font=fonte_preco)
        draw.text(
            ((W - (bbox[2] - bbox[0])) / 2, card_top + 88),
            txt_por,
            font=fonte_preco,
            fill=(0, 230, 118, 255),
        )
        cta_y = card_top + 205
    else:
        cta_y = card_top + 125

    cta = "COMENTE 'QUERO' PARA O LINK"
    bbox = draw.textbbox((0, 0), cta, font=fonte_cta)
    draw.text(
        ((W - (bbox[2] - bbox[0])) / 2, cta_y),
        cta,
        font=fonte_cta,
        fill=(255, 255, 255, 255),
    )

    img.save(caminho_png, "PNG")


def gerar_tts(texto: str, caminho_mp3: str, voz: str = "pt-BR-AntonioNeural"):
    """Gera narração via subprocesso para evitar conflito de event loop com o Playwright."""
    proc = subprocess.run(
        [
            sys.executable, "-m", "edge_tts",
            "--voice", voz,
            "--rate=+12%",
            "--text", texto,
            "--write-media", caminho_mp3,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0 or not os.path.exists(caminho_mp3):
        raise RuntimeError(f"Falha no edge-tts: {proc.stderr.strip()}")


def montar_reels_profissional(
    video_entrada: str,
    video_saida: str,
    titulo: str,
    preco_de: str = "",
    preco_por: str = "",
    desconto_pct: str = "",
) -> str:
    """Transforma review cru em Reels 9:16 com fundo desfocado, preço na tela e narração."""
    overlay_png = f"{video_saida}.overlay.png"
    audio_mp3 = f"{video_saida}.tts.mp3"

    titulo_curto = " ".join(titulo.split()[:6])
    match_pct = re.search(r"(\d+)\s*%", desconto_pct or "")
    gancho = f"BAIXOU {match_pct.group(1)}% HOJE!" if match_pct else "ACHADO EM OFERTA!"

    trecho_preco = f"Está saindo por apenas {preco_por}." if preco_por else "Está com desconto hoje."
    roteiro = (
        f"Olha esse achado no Mercado Livre: {titulo_curto}. "
        f"{trecho_preco} "
        f"Comente quero agora mesmo para receber o link oficial com desconto."
    )

    try:
        gerar_overlay_png(overlay_png, gancho, preco_de, preco_por, desconto_pct)
        gerar_tts(roteiro, audio_mp3)

        duracao_audio = obter_duracao_midia(audio_mp3)
        duracao_final = max(7.0, min(duracao_audio + 0.4, 25.0))

        filtro = (
            "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,boxblur=22:5[bg];"
            "[0:v]scale=1020:1120:force_original_aspect_ratio=decrease,"
            "eq=contrast=1.06:saturation=1.10[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2[base];"
            "[base][1:v]overlay=0:0[vout]"
        )

        cmd = [
            "ffmpeg", "-y",
            "-stream_loop", "-1", "-i", video_entrada,
            "-loop", "1", "-i", overlay_png,
            "-i", audio_mp3,
            "-filter_complex", filtro,
            "-map", "[vout]",
            "-map", "2:a:0",
            "-t", f"{duracao_final:.2f}",
            "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-map_metadata", "-1",
            "-movflags", "+faststart",
            video_saida,
        ]

        proc = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=150,
        )

        if proc.returncode != 0 or not os.path.exists(video_saida) or os.path.getsize(video_saida) == 0:
            erro_tail = (proc.stderr or "").strip().splitlines()[-3:]
            raise RuntimeError(f"Falha no FFmpeg: {' | '.join(erro_tail)}")

        return video_saida
    finally:
        for temp in (overlay_png, audio_mp3):
            if os.path.exists(temp):
                os.remove(temp)
