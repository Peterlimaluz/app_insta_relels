import os
import uuid
import requests
import pandas as pd
from datetime import datetime, timedelta
from supabase import create_client, Client

# Configurações do Supabase
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://qbnfjhfhyxhzkbpykyis.supabase.co")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "sb_publishable_rZ1pfEf_bRvs51m3tZIqlw_MMNm4cYg")
BUCKET_NAME = "videos-reels"

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

def upload_video_supabase(caminho_arquivo: str) -> str:
    """Envia o arquivo para o Supabase Storage e retorna a URL pública."""
    nome_unico = f"prod_{uuid.uuid4().hex[:10]}.mp4"
    
    with open(caminho_arquivo, 'rb') as f:
        supabase.storage.from_(BUCKET_NAME).upload(
            file=f,
            path=nome_unico,
            file_options={"content-type": "video/mp4"}
        )
    
    # Gera a URL pública direta
    url_publica = supabase.storage.from_(BUCKET_NAME).get_public_url(nome_unico)
    return url_publica

def processar_e_adicionar_ao_csv(produtos: list, csv_path: str = "agendamento.csv"):
    """Recebe a lista de produtos minerados e inclui com agendamento no CSV."""
    df_existente = pd.read_csv(csv_path) if os.path.exists(csv_path) else pd.DataFrame()

    novas_linhas = []
    # Base de horário: 30 minutos após o último agendamento existente
    proximo_horario = datetime.now() + timedelta(minutes=30)

    for item in produtos:
        legenda = (
            f"🔥 {item['titulo']}\n\n"
            f"⚠️ ATENÇÃO: Valores sujeitos a alteração dentro de 24h!\n\n"
            f"🛒 Garanta o seu no link: {item['link_afiliado']}\n\n"
            f"#ofertas #achadinhos #mercadolivre #promocao"
        )

        novas_linhas.append({
            'horario': proximo_horario.strftime('%Y-%m-%d %H:%M'),
            'video_url': item['video_supabase_url'],
            'legenda': legenda,
            'link': item['link_afiliado'],
            'status': ''
        })
        proximo_horario += timedelta(minutes=30)

    df_atualizado = pd.concat([df_existente, pd.DataFrame(novas_linhas)], ignore_index=True)
    df_atualizado.to_csv(csv_path, index=False)
    print(f"✅ {len(novas_linhas)} itens adicionados ao {csv_path} com sucesso.")