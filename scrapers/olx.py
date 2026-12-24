"""
scrapers/olx.py
───────────────
Scraper para OLX Imóveis.
Usa curl_cffi (impersonate=chrome120) para contornar bloqueio por
fingerprint TLS — requests puro tomava 403 do WAF da OLX.

O site é Next.js App Router: os anúncios vêm num array "ads":[...]
dentro de um dos chunks self.__next_f.push([1, "..."]).
"""

import json, re, time, logging
from curl_cffi import requests
from typing import Optional
from scrapers.base import Listing, salvar_debug
from utils.text    import extrair_area, extrair_numero, extrair_quartos, para_int, sanitizar_placeholder

logger   = logging.getLogger(__name__)

HEADERS = {
    "User-Agent":      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Sec-Fetch-Dest":  "document",
    "Sec-Fetch-Mode":  "navigate",
}

# Palavras que indicam aluguel, não venda — descarta o anúncio
_PALAVRAS_ALUGUEL = ("aluguel", "alugar", "mensal", "por mês", "loca", "rental", "lease")


# ── API pública ───────────────────────────────────────────────

def buscar(cfg: dict) -> list[Listing]:
    """Busca listings no OLX com filtros do config.yaml (bloco 'mercado')."""
    mc = cfg["mercado"]
    url = f"https://www.olx.com.br/imoveis/{mc['slug_olx']}"
    listings = []

    for pagina in range(1, 6):
        params = {"pe": mc["preco_max"], "ps": mc["preco_min"], "o": pagina}
        try:
            resp = requests.get(
                url, params=params, headers=HEADERS,
                timeout=15, impersonate="chrome120",
            )
            resp.raise_for_status()
        except Exception as e:
            logger.error(f"OLX erro p.{pagina}: {e}"); break

        if pagina == 1:
            salvar_debug(resp.text, "olx")

        novos = _parsear_pagina(resp.text)
        if not novos:
            break

        listings.extend(novos)
        logger.info(f"OLX p.{pagina}: {len(novos)} anúncios")
        time.sleep(1.5)

    return listings


# ── Parsing ───────────────────────────────────────────────────

def _parsear_pagina(html: str) -> list[Listing]:
    ads = _extrair_ads_rsc(html)
    if not ads:
        logger.warning("OLX: nenhum anúncio encontrado na página")
    return [l for l in (_ad_rsc_para_listing(a) for a in ads) if l]


_PADRAO_RSC_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,\s*(".*?")\]\)', re.DOTALL)


def _extrair_ads_rsc(html: str) -> list[dict]:
    """
    Cada chunk é uma string JSON (precisa de json.loads pra desescapar)
    contendo um trecho do payload RSC do Next.js. O chunk que importa
    tem um array "ads":[...] embutido no meio de um objeto maior que
    NÃO é JSON válido por si só — por isso extrai o array via
    contagem de colchetes balanceada, em vez de tentar parsear o
    chunk inteiro como JSON.
    """
    marcador = '"ads":['
    for chunk_str in _PADRAO_RSC_CHUNK.findall(html):
        try:
            texto = json.loads(chunk_str)
        except json.JSONDecodeError:
            continue

        pos = texto.find(marcador)
        if pos == -1:
            continue

        inicio = pos + len(marcador) - 1  # posição do '['
        array_txt = _extrair_array_balanceado(texto, inicio)
        if not array_txt:
            continue

        try:
            ads = json.loads(array_txt)
        except json.JSONDecodeError as e:
            logger.debug(f"OLX: array 'ads' encontrado mas JSON inválido: {e}")
            continue

        if ads and isinstance(ads, list):
            return ads

    return []


def _extrair_array_balanceado(texto: str, inicio: int) -> Optional[str]:
    """Extrai um array JSON bem-formado a partir de '[' em `inicio`,
    contando profundidade de colchetes e ignorando colchetes dentro
    de strings (ex: URLs, títulos com texto livre)."""
    profundidade = 0
    dentro_string = False
    escapando = False
    for i in range(inicio, len(texto)):
        c = texto[i]
        if escapando:
            escapando = False
            continue
        if c == "\\":
            escapando = True
            continue
        if c == '"':
            dentro_string = not dentro_string
            continue
        if dentro_string:
            continue
        if c == "[":
            profundidade += 1
        elif c == "]":
            profundidade -= 1
            if profundidade == 0:
                return texto[inicio:i + 1]
    return None


def _ad_rsc_para_listing(ad: dict) -> Optional[Listing]:
    """
    Os valores vêm como texto ('R$ 470', '46m²'), e alguns itens do array
    são publicidade, sem listId/url.
    """
    try:
        list_id = ad.get("listId")
        url     = ad.get("url", "") or ""
        if not list_id or not url:
            return None

        titulo = ad.get("subject", "") or ""

        # Aluguel disfarçado; não há descrição, só o título.
        if any(p in titulo.lower() for p in _PALAVRAS_ALUGUEL):
            return None

        props = {p.get("name"): p.get("value") for p in ad.get("properties", [])}

        area = extrair_area(str(props.get("size", "")))
        if not area:
            area = extrair_area(titulo)

        condominio = sanitizar_placeholder(extrair_numero(str(props.get("condominio", ""))))
        iptu       = sanitizar_placeholder(extrair_numero(str(props.get("iptu", ""))))

        loc = ad.get("locationDetails") or {}

        return Listing(
            id         = str(list_id),
            titulo     = titulo,
            preco      = extrair_numero(str(ad.get("price") or ad.get("priceValue") or "")),
            area       = area,
            quartos    = para_int(props.get("rooms")) or extrair_quartos(titulo),
            banheiros  = para_int(props.get("bathrooms")),
            vagas      = para_int(props.get("garage_spaces")) or 0,
            bairro     = loc.get("neighbourhood", ""),
            cidade     = loc.get("municipality", ""),
            url        = url,
            condominio = condominio,
            iptu       = iptu,
            fotos      = [i.get("original", "") for i in ad.get("images", [])[:3]],
            fonte      = "olx",
        )
    except Exception as e:
        logger.debug(f"OLX: erro ao parsear ad RSC: {e}")
        return None

