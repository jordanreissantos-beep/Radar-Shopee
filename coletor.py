import json
import os
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import firebase_admin
from firebase_admin import credentials, firestore
from google import genai

# Horário de Brasília (UTC-3)
BRT = timezone(timedelta(hours=-3))
agora = datetime.now(BRT)
periodo = "manha" if agora.hour < 12 else "tarde"
data_str = agora.strftime("%Y-%m-%d")
hora_label = "06:00" if periodo == "manha" else "13:00"


def buscar_google_trends_br():
    """Busca termos em alta no Google Trends Brasil via RSS."""
    url = "https://trends.google.com/trending/rss?geo=BR"
    termos = []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        for item in root.findall(".//item"):
            titulo = item.find("title")
            if titulo is not None and titulo.text:
                termos.append(titulo.text.strip())
        print(f"Google Trends BR: {len(termos)} termos coletados.")
    except Exception as e:
        print("Aviso Google Trends:", e)
    return termos[:20]


def buscar_mercadolivre_moda():
    """Tenta buscar tendências da categoria Moda no Mercado Livre (com fallback seguro)."""
    url = "https://api.mercadolibre.com/trends/MLB/MLB108704"
    termos = []
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            dados = json.loads(resp.read().decode("utf-8"))
        if isinstance(dados, list):
            for entry in dados:
                keyword = str(entry.get("keyword", "")).strip()
                if keyword:
                    termos.append(keyword)
        print(f"Mercado Livre Moda: {len(termos)} termos coletados.")
    except Exception as e:
        print(f"Erro Mercado Livre ({url}): {e}")
    return termos[:20]


def obter_titulos_recentes(dias=3):
    """Consulta no Firestore os títulos já gerados nos últimos N dias para evitar repetições."""
    try:
        cred_dict = json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT"])
        cred = credentials.Certificate(cred_dict)
        if not firebase_admin._apps:
            firebase_admin.initialize_app(cred)
        db = firestore.client()

        data_limite = (agora - timedelta(days=dias)).strftime("%Y-%m-%d")
        docs = db.collection("tendencias").where("data", ">=", data_limite).stream()
        titulos = []
        for doc in docs:
            dados = doc.to_dict() or {}
            titulo = str(dados.get("titulo", "")).strip()
            if titulo and titulo not in titulos:
                titulos.append(titulo)
        print(f"{len(titulos)} títulos recentes encontrados para evitar repetição.")
        return titulos
    except Exception as e:
        print("Aviso: não foi possível consultar títulos recentes:", e)
        return []


def gerar_curadoria_ia(trends_google, trends_ml, titulos_recentes=None):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    bloco_evitar = ""
    if titulos_recentes:
        lista_str = "; ".join(titulos_recentes[:80])
        bloco_evitar = (
            f"\nEVITE REPETIR estas peças que já apareceram nos últimos dias "
            f"(traga modelagens, tecidos ou propostas diferentes):\n{lista_str}\n"
        )

    prompt = f"""
Você é um especialista em vendas de moda feminina para afiliados da Shopee (foco em Shopee Vídeo 15s e Status do WhatsApp sem grupos).
Abaixo estão os termos em alta agora no Brasil ({data_str} - lote da {periodo} / {hora_label}):

Google Trends BR: {trends_google}
Mercado Livre Moda: {trends_ml}
{bloco_evitar}
Selecione e traduza para oportunidades reais de moda feminina na Shopee (exatamente 16 itens bem variados entre as 4 categorias, priorizando o que converte melhor entre R$ 49 e R$ 120 e fugindo de notícias/famosos).

ESTRATÉGIA EM PARALELO (OBRIGATÓRIO):
- 8 itens "em alta" (peças de giro rápido com grande procura, concorrencia = "media" ou "alta").
- 8 itens "micro-tendências / cauda longa" (peças específicas por tecido, detalhe, recorte ou nicho — ex.: linho, crepe duna, tricô modal, plus size elegante, moda evangélica moderna — evitando termos genéricos batidos, com concorrencia = "baixa").

Retorne EXCLUSIVAMENTE um JSON válido (sem markdown) no formato de lista de objetos:
[
  {{
    "id": "identificador-curto-unico",
    "titulo": "Nome comercial da peça (ex: Conjunto Alfaiataria Colete e Short)",
    "termo_busca_shopee": "Palavras-chave curtas e diretas para achar essa peça na busca da Shopee (ex: conjunto alfaiataria colete short feminino)",
    "categoria": "Looks & Conjuntos" | "Vestidos" | "Fitness & Íntima" | "Bolsas & Calçados",
    "periodo": "{periodo}",
    "atualizado_em": "{data_str} {hora_label}",
    "preco_min": 49,
    "preco_max": 89,
    "comissao_pct": 12,
    "score_procura": 94,
    "crescimento_24h": "+185%",
    "selo": "Alta Conversão" | "Comissão Extra" | "Desejo Imediato",
    "concorrencia": "baixa" | "media" | "alta",
    "gancho_video": "Frase exata para os 0-3s do Shopee Vídeo quebrando objeção",
    "prova_visual": "O que mostrar entre 3-10s (tecido, forro, estica, caimento)",
    "chamada_video": "Chamada direta para clique na sacolinha nos 10-15s",
    "copy_status": "Texto curto e persuasivo pronto para copiar no Status do WhatsApp (sem mencionar grupo)"
  }}
]
"""
    modelos = ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite"]
    ultimo_erro = None
    for modelo in modelos:
        for tentativa in range(1, 3):
            try:
                print(f"Tentando modelo {modelo} (tentativa {tentativa})...")
                resp = client.models.generate_content(
                    model=modelo,
                    contents=prompt,
                )
                texto = (
                    resp.text.strip()
                    .removeprefix("```json")
                    .removeprefix("```")
                    .removesuffix("```")
                    .strip()
                )
                dados = json.loads(texto)
                if isinstance(dados, list) and len(dados) > 0:
                    return dados
                raise ValueError("Resposta JSON não é uma lista não vazia.")
            except Exception as e:
                ultimo_erro = e
                print(f"Falha em {modelo} (tentativa {tentativa}): {e}")
                time.sleep(4)
    raise RuntimeError(f"Todos os modelos falharam. Último erro: {ultimo_erro}")


def salvar_firestore(itens):
    cred_dict = json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT"])
    cred = credentials.Certificate(cred_dict)
    if not firebase_admin._apps:
        firebase_admin.initialize_app(cred)
    db = firestore.client()

    batch = db.batch()
    for item in itens:
        item_id = str(item.get("id") or item.get("titulo") or "item").strip()
        doc_id = f"{data_str}_{periodo}_{item_id}"
        ref = db.collection("tendencias").document(doc_id)
        item["data"] = data_str
        item["periodo"] = periodo
        item["atualizado_em"] = f"{data_str} {hora_label}"
        item["timestamp"] = firestore.SERVER_TIMESTAMP
        batch.set(ref, item, merge=True)
    batch.commit()
    print(f"{len(itens)} itens salvos no Firestore ({data_str} - {periodo}).")

    # Limpeza automática: remove tendências com mais de 14 dias
    data_limite = (agora - timedelta(days=14)).strftime("%Y-%m-%d")
    antigos = db.collection("tendencias").where("data", "<", data_limite).stream()
    removidos = 0
    del_batch = db.batch()
    for doc in antigos:
        del_batch.delete(doc.reference)
        removidos += 1
    if removidos > 0:
        del_batch.commit()
        print(f"{removidos} tendências antigas (antes de {data_limite}) removidas.")


if __name__ == "__main__":
    t_google = buscar_google_trends_br()
    t_ml = buscar_mercadolivre_moda()
    recentes = obter_titulos_recentes(dias=3)
    itens = gerar_curadoria_ia(t_google, t_ml, recentes)
    salvar_firestore(itens)
