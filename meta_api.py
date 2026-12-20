import os
import time
import requests
from typing import Optional


class MetaPublisher:
    def __init__(
        self,
        instagram_account_id: str,
        access_token: str,
        facebook_page_id: Optional[str] = None,
        facebook_page_token: Optional[str] = None,
    ):
        self.ig_id = instagram_account_id
        self.fb_page_id = facebook_page_id or os.getenv("FB_PAGE_ID")
        self.token = access_token
        self.fb_token = facebook_page_token or access_token
        self.base_url = "https://graph.facebook.com/v21.0"

    def publicar_reels_instagram(self, video_url: str, caption: str) -> str:
        """Publica o Reels no Instagram (sem URL na legenda)."""
        create_url = f"{self.base_url}/{self.ig_id}/media"
        payload = {
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": self.token,
        }
        res = requests.post(create_url, data=payload, timeout=30).json()
        if "id" not in res:
            raise Exception(f"[Instagram] Erro ao criar container: {res}")

        container_id = res["id"]
        status_url = f"{self.base_url}/{container_id}"
        params = {"fields": "status_code", "access_token": self.token}

        for _ in range(30):
            time.sleep(5)
            status_res = requests.get(status_url, params=params, timeout=20).json()
            status_code = status_res.get("status_code")

            if status_code == "FINISHED":
                break
            elif status_code == "ERROR":
                raise Exception(f"[Instagram] Falha no processamento do vídeo: {status_res}")

        publish_url = f"{self.base_url}/{self.ig_id}/media_publish"
        pub_res = requests.post(
            publish_url,
            data={"creation_id": container_id, "access_token": self.token},
            timeout=30,
        ).json()

        if "id" not in pub_res:
            raise Exception(f"[Instagram] Erro ao publicar mídia: {pub_res}")

        return pub_res["id"]

    def comentar_facebook(self, video_id: str, mensagem: str) -> bool:
        """Publica o link de afiliado no primeiro comentário do Reel no Facebook."""
        if not video_id or not mensagem or not self.fb_token:
            return False

        comment_url = f"{self.base_url}/{video_id}/comments"
        for tentativa in range(1, 4):
            time.sleep(15 * tentativa)  # Aguarda o Reel ficar indexado para aceitar comentários
            res = requests.post(
                comment_url,
                data={"message": mensagem, "access_token": self.fb_token},
                timeout=30,
            ).json()
            if "id" in res:
                print(f"   💬 [Facebook] Primeiro comentário publicado! ID: {res['id']}")
                return True
            print(f"   ⏳ [Facebook] Tentativa {tentativa}/3 de comentar falhou: {res}")

        return False

    def publicar_facebook_pagina(
        self, video_url: str, caption: str, comentario_link: Optional[str] = None
    ) -> Optional[str]:
        """Publica Reels na Página do Facebook e posta o link no 1º comentário."""
        if not self.fb_page_id or not self.fb_token:
            return None

        init_url = f"{self.base_url}/{self.fb_page_id}/video_reels"
        init_res = requests.post(
            init_url,
            data={"upload_phase": "start", "access_token": self.fb_token},
            timeout=30,
        ).json()

        if "video_id" not in init_res:
            raise Exception(f"[Facebook Reels] Erro ao iniciar sessão: {init_res}")

        video_id = init_res["video_id"]

        upload_url = f"https://rupload.facebook.com/video-upload/v21.0/{video_id}"
        upload_res = requests.post(
            upload_url,
            headers={"Authorization": f"OAuth {self.fb_token}", "file_url": video_url},
            timeout=60,
        ).json()

        if not upload_res.get("success", False) and "id" not in upload_res:
            raise Exception(f"[Facebook Reels] Erro no envio do vídeo: {upload_res}")

        pub_res = requests.post(
            init_url,
            data={
                "upload_phase": "finish",
                "video_id": video_id,
                "video_state": "PUBLISHED",
                "description": caption,
                "access_token": self.fb_token,
            },
            timeout=30,
        ).json()

        if not pub_res.get("success", False):
            raise Exception(f"[Facebook Reels] Erro ao concluir publicação: {pub_res}")

        if comentario_link:
            self.comentar_facebook(video_id, comentario_link)

        return video_id

    def publicar_reels(
        self,
        video_url: str,
        caption_ig: Optional[str] = None,
        caption_fb: Optional[str] = None,
        comentario_fb: Optional[str] = None,
        caption: Optional[str] = None,
    ) -> dict:
        """Executa a publicação com estratégia específica para Instagram e Facebook."""
        legenda_ig = caption_ig if caption_ig is not None else (caption or "")
        legenda_fb = caption_fb if caption_fb is not None else legenda_ig
        resultados = {}

        ig_post_id = self.publicar_reels_instagram(video_url, legenda_ig)
        resultados["instagram"] = ig_post_id

        if self.fb_page_id:
            try:
                fb_post_id = self.publicar_facebook_pagina(
                    video_url,
                    legenda_fb,
                    comentario_link=comentario_fb,
                )
                resultados["facebook"] = fb_post_id
            except Exception as e:
                print(f"⚠️ Alerta Facebook (IG OK: {ig_post_id}): {e}")
                resultados["facebook_error"] = str(e)

        return resultados
