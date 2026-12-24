"""
scrapers/caixa_leilao.py
────────────────────────
Scraper para leilões Caixa Econômica Federal.

Uma busca por cidade de leilao.cidades. Fluxo (sem documentação pública):
  1. GET  busca-imovel.asp                   → abre sessão
  2. POST carregaPesquisaImoveis.asp         → só os IDs, em inputs hidden
     hdnImov1..N (IDs separados por "_")
  3. GET  detalhe-imovel.asp?hdnimovel=<id>  → única página com o "Valor de
     avaliação"; por isso 1 request por imóvel, com teto em max_detalhes

A Caixa não informa ocupação (nem no site nem no edital): situacao é sempre
"Desconhecida" e o scorer gera um alerta. O site recusa o GitHub Actions
(HTTP 403); de IP residencial funciona.

Variações de formato observadas no bloco de valores (mesmo site,
imóveis diferentes — ver _extrair_bloco_precos):
  a) "Valor mínimo de venda: R$ X (desconto de Y%)" — uma rodada só,
     já com desconto pré-calculado pela própria Caixa.
  b) "Valor mínimo de venda 1º Leilão: R$ X" — uma rodada, com o
     rótulo embutido na própria linha (sem desconto pré-calculado).
  c) "1º Leilão: R$ X" + "2º Leilão: R$ Y" — duas rodadas ainda não
     realizadas; usa sempre a primeira (é a que está aberta agora).
O cabeçalho da modalidade ("Licitação Aberta" / "Leilão SFI" em
<b>, 14pt) também está ausente em alguns imóveis sem padrão aparente
(confirmado com 2 imóveis idênticos em formato de preço, um com
cabeçalho e outro sem) — por isso o fallback para "Licitação Aberta"
quando não há cabeçalho nem rótulo de rodada.
"""

import re, time, logging, requests
from typing import Optional
from scrapers.base import LeilaoListing, salvar_debug
from utils.text    import brl_para_float
from utils.bairro  import normalizar

logger    = logging.getLogger(__name__)
SITE_ROOT = "https://venda-imoveis.caixa.gov.br/"
BASE_URL  = SITE_ROOT + "sistema/"
BUSCA_URL = BASE_URL + "busca-imovel.asp"
HEADERS   = {
    "User-Agent":       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer":          BUSCA_URL,
    "X-Requested-With": "XMLHttpRequest",
}

# Códigos internos da Caixa extraídos do form ao vivo (set/2026) — não
# documentados publicamente, conferir se algum dia pararem de bater.
_TIPO_MAP = {"apartamento": "2", "casa": "1", "outros": "3", "indiferente": "4"}

# Código de cidade da Caixa por nome — achado ao vivo via
# carregaListaCidades.asp (busca-imovel.asp, campo cmb_estado=SP).
# Chave em nomes normalizados (utils.bairro.normalizar) pra casar com
# leilao.cidades do config.yaml (a MESMA lista de nomes usada por
# scrapers/resale.py) — evita manter 2 listas de cidade divergentes.
_CODIGO_CIDADE_SP = {
    "sao paulo":  "9859",
    "campinas":   "9205",
    "piracicaba": "9682",
}

_PAUSA_ENTRE_DETALHES  = 0.4   # segundos — não martelar o site
_MAX_DETALHES_PADRAO   = 150   # teto de segurança se config não especificar (POR CIDADE, não total)


# ── API pública ───────────────────────────────────────────────

def buscar(cfg: dict) -> list[LeilaoListing]:
    lc      = cfg.get("leilao", {})
    estados = lc.get("estados", ["SP"])
    tipo    = _TIPO_MAP.get(lc.get("tipo", "apartamento"), "2")
    max_detalhes = lc.get("max_detalhes", _MAX_DETALHES_PADRAO)
    cidades = _resolver_codigos_cidade(lc.get("cidades", []))

    listings = []
    for estado in estados:
        for cidade in cidades:
            listings.extend(_buscar_estado(estado, cidade, tipo, max_detalhes))
    return listings


def _resolver_codigos_cidade(nomes: list[str]) -> list[str]:
    codigos = []
    for nome in nomes:
        codigo = _CODIGO_CIDADE_SP.get(normalizar(nome))
        if codigo:
            codigos.append(codigo)
        else:
            logger.warning(f"Caixa: sem código conhecido pra cidade '{nome}' — pulando")
    return codigos


# ── Coleta por estado ─────────────────────────────────────────

def _buscar_estado(estado: str, cidade: str, tipo: str, max_detalhes: int) -> list[LeilaoListing]:
    s = requests.Session()
    s.headers.update(HEADERS)

    rotulo = f"{estado}/{cidade}"

    try:
        s.get(BUSCA_URL, timeout=20)
        ids = _listar_ids(s, estado, cidade, tipo)
    except requests.RequestException as e:
        logger.error(f"Caixa ({rotulo}): {e}")
        return []

    if not ids:
        logger.warning(f"Caixa ({rotulo}): 0 imóveis na busca — site mudou de novo?")
        return []

    logger.info(f"Caixa ({rotulo}): {len(ids)} imóveis encontrados na busca")
    if len(ids) > max_detalhes:
        logger.warning(
            f"Caixa ({rotulo}): limitando a {max_detalhes} de {len(ids)} imóveis "
            f"(leilao.max_detalhes no config.yaml) — evita martelar o site"
        )
        ids = ids[:max_detalhes]

    listings = []
    for imovel_id in ids:
        try:
            detalhe = _buscar_detalhe(s, imovel_id, estado)
            if detalhe:
                listings.append(detalhe)
        except requests.RequestException as e:
            logger.debug(f"Caixa: falha ao buscar detalhe de {imovel_id}: {e}")
        time.sleep(_PAUSA_ENTRE_DETALHES)

    logger.info(f"Caixa ({rotulo}): {len(listings)} imóveis com detalhe coletado")
    return listings


def _listar_ids(s: requests.Session, estado: str, cidade: str, tipo: str) -> list[str]:
    resp = s.post(BASE_URL + "carregaPesquisaImoveis.asp", data={
        "hdn_estado": estado, "hdn_cidade": cidade, "hdn_bairro": "",
        "hdn_tp_venda": "", "hdn_tp_imovel": tipo, "hdn_area_util": "",
        "hdn_faixa_vlr": "", "hdn_quartos": "", "hdn_vg_garagem": "",
        "strValorSimulador": "", "strAceitaFGTS": "", "strAceitaFinanciamento": "",
    }, timeout=20)
    resp.encoding = "utf-8"

    # ERROR (não warning/exceção): é o que o painel de fontes captura
    # (main._CapturaErros). Sem isso, um bloqueio vira "0 leilões" mudo.
    if resp.status_code != 200:
        logger.error(f"Caixa: busca recusada (HTTP {resp.status_code}), cidade {cidade}")
        return []

    if "Nenhum" in resp.text or "Ocorreu" in resp.text:
        return []

    paginas = re.findall(r"id='hdnImov\d+' value=([^>]*)>", resp.text)
    ids = [i for pagina in paginas for i in pagina.split("_") if i]

    if not ids:
        salvar_debug(resp.text, "caixa")
        titulo = re.search(r"<title>([^<]*)", resp.text, re.I)
        logger.error(
            f"Caixa: resposta sem lista de imóveis, cidade {cidade} "
            f"({len(resp.text)} bytes, título: {titulo.group(1).strip()[:60] if titulo else '—'})"
        )

    return ids


# ── Detalhe por imóvel ─────────────────────────────────────────

def _buscar_detalhe(s: requests.Session, imovel_id: str, estado: str) -> Optional[LeilaoListing]:
    resp = s.get(BASE_URL + "detalhe-imovel.asp", params={"hdnimovel": imovel_id}, timeout=20)
    resp.encoding = "utf-8"
    html = resp.text

    precos = _extrair_bloco_precos(html)
    if not precos:
        return None
    preco, avaliacao, rotulo_rodada = precos
    if not preco or not avaliacao:
        return None

    return LeilaoListing(
        id          = imovel_id,
        preco       = preco,
        avaliacao   = avaliacao,
        modalidade  = _extrair_modalidade(html, rotulo_rodada),
        situacao    = "Desconhecida",
        estado      = estado,
        url_edital  = f"{BASE_URL}detalhe-imovel.asp?hdnimovel={imovel_id}",
        titulo      = _extrair_titulo(html),
        area        = _extrair_area(html),
        quartos     = _extrair_quartos(html),
        endereco    = _extrair_endereco(html),
        cidade      = _extrair_cidade(html),
        foto        = _extrair_foto(html),
    )


def _extrair_bloco_precos(html: str) -> Optional[tuple]:
    """
    Retorna (preco, avaliacao, rotulo_rodada). Cobre as 3 variações de
    formato documentadas no docstring do módulo. rotulo_rodada é
    "1º Leilão"/"2º Leilão" quando embutido na linha de preço, ou
    None quando o formato já vem com desconto pré-calculado.
    """
    m_aval = re.search(r"Valor de avalia..o:\s*R\$\s*([\d.,]+)", html)
    if not m_aval:
        return None
    avaliacao = brl_para_float(m_aval.group(1))

    rodadas = re.findall(
        r"Valor m.nimo de venda\s*(1.\s*Leil.o|2.\s*Leil.o)?\s*:\s*R\$\s*([\d.,]+)", html,
    )
    if not rodadas:
        return None

    rotulo, valor_txt = rodadas[0]  # primeira rodada listada = a aberta agora
    preco = brl_para_float(valor_txt)
    return preco, avaliacao, (rotulo.strip() or None)


def _extrair_modalidade(html: str, rotulo_rodada: Optional[str]) -> str:
    m = re.search(r"font-size:\s*14pt;'>\s*<b>([^<]+)</b>", html)
    if m:
        return m.group(1).strip()
    if rotulo_rodada:
        return rotulo_rodada.replace("°", "º")
    return "Licitação Aberta"


def _extrair_area(html: str) -> Optional[float]:
    m = re.search(r"rea total\s*=\s*<strong>([\d.,]+)m2</strong>", html)
    if not m:
        m = re.search(r"rea privativa\s*=\s*<strong>([\d.,]+)m2</strong>", html)
    return brl_para_float(m.group(1)) if m else None


def _extrair_quartos(html: str) -> Optional[int]:
    m = re.search(r"Quartos:\s*<strong>(\d+)</strong>", html)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*Quartos?", _extrair_descricao(html) or "")
    return int(m.group(1)) if m else None


def _extrair_descricao(html: str) -> Optional[str]:
    m = re.search(r"Descri..o:</strong><br>([^<]*)</p>", html)
    return m.group(1) if m else None


def _extrair_endereco(html: str) -> str:
    m = re.search(r"<strong>Endere.o:</strong><br>([^<]+)</p>", html)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def _extrair_cidade(html: str) -> str:
    m = re.search(r"Comarca:\s*<strong>([^<]+)</strong>", html)
    if not m:
        return ""
    comarca = m.group(1).strip()
    cidade, _, _uf = comarca.rpartition("-")
    return cidade.strip().title() if cidade else comarca.title()


def _extrair_titulo(html: str) -> str:
    m = re.search(r"Tipo de im.vel:\s*<strong>([^<]+)</strong>", html)
    tipo = m.group(1).strip() if m else "Imóvel"
    cidade = _extrair_cidade(html)
    return f"{tipo} — {cidade}" if cidade else tipo


def _extrair_foto(html: str) -> Optional[str]:
    m = re.search(r"preview\.src=[\"']([^\"']+)[\"']", html)
    if not m:
        m = re.search(r"class='fotoimovel'[^>]*src='([^']+)'", html)
    return (SITE_ROOT + m.group(1).lstrip("/")) if m else None
