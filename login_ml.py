import os
from playwright.sync_api import sync_playwright

user_data_dir = os.path.join(os.getcwd(), "ml_perfil_sessao")

print("🚀 Abrindo navegador para login no Mercado Livre...")
print("👉 Faça seu login completo na janela do navegador.")
print("👉 Quando terminar de logar e estiver na sua conta, volte aqui e aperte ENTER.")

with sync_playwright() as p:
    context = p.chromium.launch_persistent_context(
        user_data_dir=user_data_dir,
        headless=False,
        args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
        no_viewport=True,
    )
    page = context.pages[0] if context.pages else context.new_page()
    page.goto("https://www.mercadolivre.com.br")

    input("\n✅ Pressione ENTER aqui no terminal assim que concluir o login... ")
    print("💾 Sessão salva com sucesso!")
    context.close()