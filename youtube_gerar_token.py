import os
import pickle
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ['https://www.googleapis.com/auth/youtube.upload']

def gerar_token():
    if os.path.exists('youtube_token.pickle'):
        os.remove('youtube_token.pickle')
        print("Ficheiro pickle antigo removido.")

    flow = InstalledAppFlow.from_client_secrets_file('client_secrets.json', SCOPES)
    creds = flow.run_local_server(port=0)

    with open('youtube_token.pickle', 'wb') as token_file:
        pickle.dump(creds, token_file)
    print("\n[OK] youtube_token.pickle gerado com sucesso!")

if __name__ == '__main__':
    gerar_token()