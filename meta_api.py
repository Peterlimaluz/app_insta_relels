import time
import requests
from typing import Optional

class MetaPublisher:
    def __init__(
        self, 
        instagram_account_id: str, 
        access_token: str, 
        facebook_page_id: Optional[str] = None,
        facebook_page_token: Optional[str] = None
    ):
        self.ig_id = instagram_account_id
        self.fb_page_id = facebook_page_id or "141202902413467"
        self.token = access_token
        # Usa o token dedicado da Página para o Facebook; se não houver, usa o token principal
        self.fb_token = facebook_page_token or access_token
        self.base_url = "https://graph.facebook.com/v21.0"

    def publicar_reels_instagram(self, video_url: str, caption: str) -> str:
        """Publica o Reels na conta do Instagram."""
        create_url = f"{self.base_url}/{self.ig_id}/media"
        payload = {
            'media_type': 'REELS',
            'video_url': video_url,
            'caption': caption,
            'access_token': self.token
        }
        res = requests.post(create_url, data=payload).json()
        if 'id' not in res:
            raise Exception(f"[Instagram] Erro ao criar container: {res}")

        container_id = res['id']
        status_url = f"{self.base_url}/{container_id}"
        params = {'fields': 'status_code', 'access_token': self.token}
        
        for _ in range(30):
            time.sleep(5)
            status_res = requests.get(status_url, params=params).json()
            status_code = status_res.get('status_code')
            
            if status_code == 'FINISHED':
                break
            elif status_code == 'ERROR':
                raise Exception("[Instagram] Falha no processamento do vídeo pela Meta.")

        publish_url = f"{self.base_url}/{self.ig_id}/media_publish"
        pub_payload = {
            'creation_id': container_id,
            'access_token': self.token
        }
        pub_res = requests.post(publish_url, data=pub_payload).json()
        
        if 'id' not in pub_res:
            raise Exception(f"[Instagram] Erro ao publicar mídia: {pub_res}")

        return pub_res['id']

    def publicar_facebook_pagina(self, video_url: str, caption: str) -> str | None:
        """Publica o vídeo especificamente no Facebook Reels da Página."""
        if not self.fb_page_id or not self.fb_token:
            return None

        # 1. Iniciar a sessão de upload de Reels usando o ID explícito da Página
        init_url = f"{self.base_url}/{self.fb_page_id}/video_reels"
        init_payload = {
            'upload_phase': 'start',
            'access_token': self.fb_token
        }
        init_res = requests.post(init_url, data=init_payload).json()
        
        if 'video_id' not in init_res:
            raise Exception(f"[Facebook Reels] Erro ao iniciar sessão: {init_res}")

        video_id = init_res['video_id']

        # 2. Fazer o envio do arquivo do vídeo via file_url para o nó do vídeo
        upload_url = f"https://rupload.facebook.com/video-upload/v21.0/{video_id}"
        upload_headers = {
            'Authorization': f'OAuth {self.fb_token}',
            'file_url': video_url
        }
        upload_res = requests.post(upload_url, headers=upload_headers).json()
        
        if not upload_res.get('success', False) and 'id' not in upload_res:
            raise Exception(f"[Facebook Reels] Erro no envio do vídeo: {upload_res}")

        # 3. Publicar o Reels no feed de Reels da Página usando o ID explícito
        publish_url = f"{self.base_url}/{self.fb_page_id}/video_reels"
        publish_payload = {
            'upload_phase': 'finish',
            'video_id': video_id,
            'video_state': 'PUBLISHED',
            'description': caption,
            'access_token': self.fb_token
        }
        pub_res = requests.post(publish_url, data=publish_payload).json()
        
        if not pub_res.get('success', False):
            raise Exception(f"[Facebook Reels] Erro ao concluir publicação: {pub_res}")

        return video_id

    def publicar_reels(self, video_url: str, caption: str) -> dict:
        """Executa a publicação no Instagram e na Página do Facebook."""
        resultados = {}

        # 1. Instagram
        ig_post_id = self.publicar_reels_instagram(video_url, caption)
        resultados['instagram'] = ig_post_id

        # 2. Facebook
        if self.fb_page_id:
            try:
                fb_post_id = self.publicar_facebook_pagina(video_url, caption)
                resultados['facebook'] = fb_post_id
            except Exception as e:
                print(f"⚠️ Alerta Facebook: Falha ao postar no Facebook, mas Instagram foi publicado com sucesso (IG ID: {ig_post_id}). Erro: {e}")
                resultados['facebook_error'] = str(e)

        return resultados