"""
notifier/dashboard.py
──────────────────────
Gera data/dashboard.html: abas Mercado e Leilão, cada uma com uma aba por
cidade e um card por imóvel. HTML por f-string; dashboard.css e dashboard.js
entram embutidos, então o resultado é um arquivo só.

Mercado (--tier 1) e Leilão (--tier 3) rodam em execuções separadas. Cada um
guarda o próprio HTML em cache, e quem não rodou agora reaproveita o seu; sem
isso, rodar um apagaria a aba do outro.
"""

import html
import logging
import os
import re
import shutil
import unicodedata
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, TYPE_CHECKING

import yaml

from utils.memoria import DIAS_RETENCAO

if TYPE_CHECKING:
    from scorers.base import ScoreResult, LeilaoScoreResult

logger = logging.getLogger(__name__)

REFERENCIAS_CALIBRADAS_PATH = "referencias_calibradas.yaml"

# Nome exibido do app (título da aba, topo, nome instalado). Só apresentação:
# GITHUB_REPO e as chaves de localStorage ('imovel-bot-*') seguem com o nome
# antigo de propósito — trocá-las apagaria o token que o usuário já salvou.
_NOME_APP = "Domus"

# Página de criação do token já preenchida (nome, validade e permissão). O
# repositório não dá pra preencher por URL — o usuário escolhe na página.
_URL_NOVO_TOKEN = (
    "https://github.com/settings/personal-access-tokens/new"
    "?name=Domus&target_name=PedroZak&expires_in=365&actions=write"
)

# Marca (casa com porta em arco romano, mesma de pwa/icon.svg) — inline pra não depender
# de arquivo externo no dashboard aberto localmente (file://).
_LOGO_SVG = (
    '<svg class="logo" viewBox="0 0 64 64" aria-hidden="true">'
    '<rect width="64" height="64" rx="14" fill="#2563eb"/>'
    '<path d="M14 31L32 15l18 16v19H14z" fill="none" stroke="#fff" '
    'stroke-width="3.5" stroke-linejoin="round"/>'
    '<path d="M26.5 50V41a5.5 5.5 0 0 1 11 0v9" fill="none" stroke="#fff" '
    'stroke-width="3" stroke-linejoin="round"/></svg>'
)

_MESES_ABREV = {1: "Jan", 2: "Fev", 3: "Mar", 4: "Abr", 5: "Mai", 6: "Jun",
                7: "Jul", 8: "Ago", 9: "Set", 10: "Out", 11: "Nov", 12: "Dez"}


def _fmt_data_curta(dt: datetime) -> str:
    """'22/Set' — sem hora nem ano, pro header não ocupar espaço à toa.
    Mês abreviado em pt-BR na mão (não dá pra confiar em locale do SO)."""
    return f"{dt.day:02d}/{_MESES_ABREV[dt.month]}"


_CACHE_MERCADO = "data/_dash_cache_mercado.html"
_CACHE_LEILAO  = "data/_dash_cache_leilao.html"

# chave do breakdown → (label de exibição, pontuação máxima do critério)
# ver scorers/mercado.py — docstring do módulo + cada função _criterio_*
_CRITERIOS = {
    "preco":  ("Preço/m²",        35),
    "yield":  ("Yield",           25),
    "walk":   ("Caminhabilidade",  8),
    "carry":  ("Condomínio",      20),
    "bairro": ("Bairro-alvo",     10),
    "area":   ("Metragem",        10),
    "bonus":  ("Bônus",           20),
}

# ver scorers/leilao.py — docstring do módulo + cada função _criterio_*
_CRITERIOS_LEILAO = {
    "desconto":   ("Desconto",   70),
    "modalidade": ("Modalidade", 20),
    "area":       ("Metragem",   10),
}

_FONTE_LEILAO_LABEL = {"caixa_leilao": "Caixa", "resale": "Resale"}
_FONTE_LEILAO_EMOJI = {"caixa_leilao": "🏦", "resale": "🏷️"}

# Prefixo que identifica um bloco de saúde dentro do HTML de um tier (que
# fica no cache em disco) — usado pra saber se há algo a mostrar mesmo
# quando nenhum imóvel foi aprovado.
_MARCA_SAUDE = 'class="saude'


# ── API pública ───────────────────────────────────────────────

def salvar_e_abrir(
    resultados_mercado: Optional[dict] = None,
    resultados_leilao: Optional[dict] = None,
    path: str = "data/dashboard.html",
    abrir: bool = True,
    saude_mercado: Optional[list] = None,
    saude_leilao: Optional[list] = None,
) -> str:
    """
    Gera o dashboard HTML, salva em `path` e abre no navegador padrão
    (exceto em CI — GitHub Actions define a env var CI automaticamente).
    Retorna o path absoluto do arquivo escrito.

    `resultados_mercado`: {nome_da_regiao: list[ScoreResult]} — Tier 1.
    `resultados_leilao`:  {nome_da_fonte:  list[LeilaoScoreResult]} — Tier 3.
    Regiões/fontes com lista vazia são descartadas antes de montar as
    abas. Passar `None` (em vez de `{}`) pra um dos dois significa
    "esse tier não rodou agora" — reaproveita o cache da última rodada
    (ver docstring do módulo) em vez de mostrar a aba vazia.

    `saude_mercado` / `saude_leilao`: lista de dicts por fonte
    ({escopo, fonte, coletados, erro, recuperados}) — painel "Fontes" no
    topo do tier. Só é usado quando o tier rodou agora; quando o tier vem
    do cache, o painel da última rodada dele já está dentro do HTML salvo.
    """
    destino = Path(path)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        _montar_html(resultados_mercado, resultados_leilao, saude_mercado, saude_leilao),
        encoding="utf-8",
    )

    caminho_absoluto = str(destino.resolve())

    if abrir and not os.getenv("CI"):
        try:
            url = destino.resolve().as_uri()
            if not _abrir_no_chrome(url):
                logger.debug("Chrome não encontrado — abrindo no navegador padrão.")
                webbrowser.open(url)
        except Exception as e:
            logger.warning(f"Não consegui abrir o navegador automaticamente: {e}")

    return caminho_absoluto


def _abrir_no_chrome(url: str) -> bool:
    """
    Abre especificamente no Chrome, não no navegador padrão do Windows.
    Procura o chrome.exe nos caminhos usuais de instalação; se não
    achar em nenhum, retorna False pra quem chamou cair no navegador
    padrão (não trava a geração do dashboard por causa disso).
    """
    candidatos = [
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                     "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                     "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Google", "Chrome", "Application", "chrome.exe"),
    ]
    chrome_path = next((c for c in candidatos if c and os.path.isfile(c)), None)
    if not chrome_path:
        chrome_path = shutil.which("chrome") or shutil.which("google-chrome")
    if not chrome_path:
        return False

    # Barra normal em vez de contrabarra do Windows — o webbrowser
    # module usa shlex.split() nesse comando, que trata "\" como
    # caractere de escape e quebraria o caminho.
    chrome_cmd = chrome_path.replace("\\", "/")
    webbrowser.get(f'"{chrome_cmd}" %s').open(url)
    return True


# ── Montagem do documento ────────────────────────────────────────

def _montar_html(
    resultados_mercado: Optional[dict], resultados_leilao: Optional[dict],
    saude_mercado: Optional[list] = None, saude_leilao: Optional[list] = None,
) -> str:
    gerado_em = _fmt_data_curta(datetime.now())
    calibracao = _ler_data_calibragem()

    mercado_html, mercado_qtd = _preparar_tier(
        resultados_mercado, _CACHE_MERCADO, _montar_card_mercado,
        "🔍 Nenhum imóvel de mercado aprovado ainda.", saude_mercado,
    )
    leilao_html, leilao_qtd = _preparar_tier(
        resultados_leilao, _CACHE_LEILAO, _montar_card_leilao,
        "🔍 Nenhum imóvel de leilão aprovado ainda.", saude_leilao,
    )

    tem_saude = _MARCA_SAUDE in mercado_html or _MARCA_SAUDE in leilao_html
    if mercado_qtd == 0 and leilao_qtd == 0 and not tem_saude:
        corpo = '<div class="vazio"><p>🔍 Nenhum imóvel aprovado ainda.</p></div>'
    else:
        tiers = [("mercado", "🏠 Mercado", mercado_qtd), ("leilao", "🏦 Leilão", leilao_qtd)]
        corpo = (
            _montar_controles()
            + _montar_tier_nav(tiers)
            + f'<div class="atualizado">Atualizado {gerado_em}</div>'
            + _montar_tier_panel("mercado", 0, mercado_html)
            + _montar_tier_panel("leilao", 1, leilao_html)
        )

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_NOME_APP}</title>
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" href="icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="icon.svg">
<meta name="theme-color" content="#0f1115">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="{_NOME_APP}">
<script>{_JS_TEMA_INICIAL}</script>
<style>{_CSS}</style>
</head>
<body>
<header>
  <div class="header-top">
    {_LOGO_SVG}
    <h1>{_NOME_APP}</h1>
    <div class="header-actions">
      <button type="button" class="btn-config" onclick="abrirConfig()" title="Configurações" aria-label="Configurações">⚙</button>
      <button type="button" id="theme-toggle" class="theme-toggle" onclick="alternarTema()" title="Alternar modo escuro" aria-label="Alternar modo escuro">🌙</button>
    </div>
  </div>
</header>

<button type="button" id="btn-rodar" class="btn-rodar" onclick="rodarAgora()" title="Rodar agora (busca novos imóveis via GitHub Actions)" aria-label="Rodar agora">⟳</button>

<div id="modal-config" class="modal-overlay" style="display:none" onclick="if(event.target===this) fecharConfig()">
  <div class="modal">
    <h2>⚙ Configurações</h2>
    <p class="modal-hint">🔧 Última calibração de preços: <b>{_esc(calibracao)}</b></p>
    <a class="btn-token" href="{_esc(_URL_NOVO_TOKEN)}" target="_blank" rel="noopener noreferrer">🔑 Gerar token no GitHub</a>
    <p class="modal-hint">
      Entre na sua conta. Em <b>Repository access</b>, marque <b>Only select
      repositories</b> e escolha <b>imovel-bot</b>. Toque em <b>Generate
      token</b>, copie e cole abaixo. O resto já vem preenchido.
    </p>
    <p class="modal-hint">
      Fica guardado só neste navegador e vale 1 ano. Quando vencer, gere outro aqui.
    </p>
    <label>Token (PAT)
      <input type="password" id="cfg-token" placeholder="github_pat_...">
    </label>
    <label>Tier a rodar
      <select id="cfg-tier">
        <option value="1">1 — Mercado</option>
        <option value="3">3 — Leilão</option>
      </select>
    </label>
    <div class="modal-botoes">
      <button type="button" onclick="salvarConfig()">Salvar</button>
      <button type="button" onclick="fecharConfig()">Cancelar</button>
    </div>
  </div>
</div>

<main>
{corpo}
</main>
<script>{_JS}</script>
<script>
// Service worker só existe quando servido via GitHub Pages (https://...).
// No dashboard local (file://), 'serviceWorker' nem aparece em navigator
// nesse protocolo — este bloco vira no-op silencioso, não quebra nada.
if ('serviceWorker' in navigator && location.protocol !== 'file:') {{
  navigator.serviceWorker.register('sw.js').catch(() => {{}});
}}
</script>
</body>
</html>
"""


def _ler_data_calibragem(path: str = REFERENCIAS_CALIBRADAS_PATH) -> str:
    """
    Lê 'gerado_em' de referencias_calibradas.yaml (mesmo arquivo que
    main.py mescla no config — ver _mesclar_calibragem). Retorna texto
    amigável pro header; nunca levanta exceção — falha aqui não pode
    quebrar a geração do dashboard.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            dados = yaml.safe_load(f) or {}
        bruto = dados.get("gerado_em")
        if not bruto:
            return "nunca rodada"
        dt = datetime.fromisoformat(str(bruto))
        return _fmt_data_curta(dt)
    except FileNotFoundError:
        return "nunca rodada"
    except Exception as e:
        logger.debug(f"Não consegui ler data de calibragem: {e}")
        return "desconhecida"


def _preparar_tier(
    resultados: Optional[dict], cache_path: str, montar_card_fn, msg_vazio: str,
    saude: Optional[list] = None,
) -> tuple:
    """
    Gera o HTML (sub-abas + cards) de um tier a partir de `resultados`
    e atualiza o cache em disco — ou, se `resultados` é None (esse
    tier não rodou nessa invocação), reaproveita o cache da última
    rodada. Ver docstring do módulo pra explicação completa do porquê
    do cache. Retorna (html, quantidade_total_de_aprovados).
    """
    if resultados is not None:
        grupos = {nome: r for nome, r in resultados.items() if r}
        total = sum(len(r) for r in grupos.values())
        html_tier = _montar_saude(saude) + (
            _montar_subtabs(grupos, montar_card_fn) if grupos
            else f'<div class="vazio"><p>{_esc(msg_vazio)}</p></div>'
        )
        try:
            Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
            Path(cache_path).write_text(f"{total}\n{html_tier}", encoding="utf-8")
        except Exception as e:
            logger.warning(f"Não consegui salvar cache do dashboard ({cache_path}): {e}")
        return html_tier, total

    try:
        bruto = Path(cache_path).read_text(encoding="utf-8")
        primeira_linha, _, resto = bruto.partition("\n")
        return resto, int(primeira_linha)
    except (FileNotFoundError, ValueError) as e:
        logger.debug(f"Sem cache prévio pra {cache_path} ({e}) — mostrando vazio")
        return f'<div class="vazio"><p>{_esc(msg_vazio)}</p></div>', 0


def _montar_saude(saude: Optional[list]) -> str:
    """
    Painel "Fontes": quanto cada scraper trouxe nesta rodada, se foi
    bloqueado/deu erro e quantos anúncios vieram da memória em vez da
    coleta. Fechado por padrão; o resumo já avisa se algo deu errado —
    inclusive "0 anúncios" sem erro, que também é suspeito.
    """
    if not saude:
        return ""

    com_problema = [i for i in saude if i.get("erro") or not i.get("coletados")]
    if com_problema:
        classe, resumo = "saude saude-alerta", f"⚠️ {len(com_problema)} fonte(s) com problema"
    else:
        classe, resumo = "saude saude-ok", "✅ todas as fontes responderam"

    grupos: dict = {}
    for item in saude:
        grupos.setdefault(item["escopo"], []).append(item)

    linhas = "".join(
        f'<div class="saude-linha"><span class="saude-escopo">{_esc(escopo)}</span>'
        f'<span class="saude-chips">{"".join(_chip_fonte(i) for i in itens)}</span></div>'
        for escopo, itens in grupos.items()
    )
    return f"""<details class="{classe}">
  <summary>📡 Fontes · {resumo}</summary>
  <div class="saude-corpo">
    {linhas}
    <p class="saude-nota">Rodada de {_fmt_data_curta(datetime.now())}. Anúncio que não aparece numa
    rodada fica até {DIAS_RETENCAO} dias na lista, marcado com "visto há …"
    (a ordem dos portais muda a cada consulta e a OLX às vezes bloqueia).</p>
  </div>
</details>"""


def _chip_fonte(item: dict) -> str:
    problema = bool(item.get("erro")) or not item.get("coletados")
    detalhes = []
    if item.get("erro"):
        detalhes.append(_esc(item["erro"]))
    elif not item.get("coletados"):
        detalhes.append("sem resultados")
    if item.get("recuperados"):
        detalhes.append(f'+{item["recuperados"]} da memória')
    extra = f' <small>{" · ".join(detalhes)}</small>' if detalhes else ""
    return (
        f'<span class="chip {"chip-erro" if problema else "chip-ok"}">'
        f'{"⚠️ " if problema else ""}{_esc(item["fonte"])} {item.get("coletados", 0)}{extra}</span>'
    )


def _fmt_visto_ha(iso: str) -> str:
    """'2026-10-21T12:00:00+00:00' -> 'há 2 d' / 'há 5 h' / 'há 20 min'."""
    try:
        seg = (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()
    except (TypeError, ValueError):
        return ""
    if seg < 3600:
        return f"há {max(1, int(seg // 60))} min"
    if seg < 86400:
        return f"há {int(seg // 3600)} h"
    return f"há {int(seg // 86400)} d"


def _montar_visto(listing) -> str:
    """Selo do card recuperado da memória (utils/memoria.py); vazio nos frescos."""
    if not getattr(listing, "visto_por_ultimo", None):
        return ""
    return (
        f'<div class="card-visto">🕒 Não apareceu nesta rodada · visto por último '
        f'{_fmt_visto_ha(listing.visto_por_ultimo)}</div>'
    )


def _montar_subtabs(grupos: dict, montar_card_fn) -> str:
    nomes = list(grupos.keys())
    slugs = {nome: _slugify(nome) for nome in nomes}
    return _montar_tab_nav(nomes, slugs, grupos) + _montar_tab_paineis(nomes, slugs, grupos, montar_card_fn)


def _montar_tier_nav(tiers: list) -> str:
    """tiers: [(slug, label, quantidade), ...]"""
    botoes = []
    for i, (slug, label, qtd) in enumerate(tiers):
        ativo = " active" if i == 0 else ""
        botoes.append(
            f'<button class="tier-btn{ativo}" data-tier="{slug}" '
            f'onclick="mostrarTier(\'{slug}\')">{_esc(label)} ({qtd})</button>'
        )
    return f'<nav class="tier-nav">{"".join(botoes)}</nav>'


def _montar_tier_panel(slug: str, indice: int, conteudo: str) -> str:
    display = "block" if indice == 0 else "none"
    return f'<div class="tier-panel" data-tier="{slug}" style="display:{display}">{conteudo}</div>'


def _montar_controles() -> str:
    return """<details class="controles">
  <summary>🔍 Filtros e ordenação <span id="filtros-badge" class="filtros-badge" hidden></span></summary>
  <div class="controles-corpo">
    <label>Ordenar por
      <select id="ordenar" onchange="atualizar()">
        <option value="score-desc">Score (maior primeiro)</option>
        <option value="score-asc">Score (menor primeiro)</option>
        <option value="preco-asc">Preço (menor primeiro)</option>
        <option value="preco-desc">Preço (maior primeiro)</option>
        <option value="area-desc">Área (maior primeiro)</option>
        <option value="area-asc">Área (menor primeiro)</option>
        <option value="precom2-asc">Preço/m² (menor primeiro)</option>
        <option value="precom2-desc">Preço/m² (maior primeiro)</option>
      </select>
    </label>
    <label>Preço min. <input type="number" id="preco-min" oninput="atualizar()" placeholder="R$"></label>
    <label>Preço máx. <input type="number" id="preco-max" oninput="atualizar()" placeholder="R$"></label>
    <label>Área min. <input type="number" id="area-min" oninput="atualizar()" placeholder="m²"></label>
    <label>Área máx. <input type="number" id="area-max" oninput="atualizar()" placeholder="m²"></label>
    <button type="button" onclick="limparFiltros()">Limpar filtros</button>
  </div>
</details>"""


def _montar_tab_nav(nomes: list, slugs: dict, regioes: dict) -> str:
    botoes = []
    for i, nome in enumerate(nomes):
        ativo = " active" if i == 0 else ""
        qtd = len(regioes[nome])
        botoes.append(
            f'<button class="tab-btn{ativo}" data-tab="{slugs[nome]}" '
            f'onclick="mostrarTab(\'{slugs[nome]}\')">{_esc(nome)} ({qtd})</button>'
        )
    return f'<nav class="tab-nav">{"".join(botoes)}</nav>'


def _montar_tab_paineis(nomes: list, slugs: dict, regioes: dict, montar_card_fn) -> str:
    paineis = []
    for i, nome in enumerate(nomes):
        display = "grid" if i == 0 else "none"
        cards = "".join(montar_card_fn(r) for r in regioes[nome])
        paineis.append(
            f'<div class="tab-panel" data-tab="{slugs[nome]}" style="display:{display}">'
            f"{cards}"
            f'<div class="mais"><span class="mais-txt"></span>'
            f'<button type="button" onclick="mostrarMais(this)">Mostrar mais</button></div>'
            f"</div>"
        )
    return "".join(paineis)


def _montar_card_mercado(r: "ScoreResult") -> str:
    l = r.listing
    fonte_emoji = {"olx": "🟠", "zap": "🔵", "vivareal": "🟢", "quintoandar": "🟣"}.get(l.fonte, "🏠")

    if l.fotos and l.fotos[0]:
        foto_html = f'<img src="{_esc(l.fotos[0])}" alt="" loading="lazy">'
    else:
        foto_html = '<div class="sem-foto">sem foto</div>'

    just_html = "".join(f"<li>{_esc(j)}</li>" for j in r.justificativas)
    justificativas_html = f'<ul class="justificativas">{just_html}</ul>' if just_html else ""
    detalhes_html = _montar_breakdown(r.breakdown) + justificativas_html + _montar_flip(r)

    return f"""<article class="card{' card-antigo' if l.visto_por_ultimo else ''}" data-score="{r.score}" data-preco="{l.preco or ''}" \
data-area="{l.area or ''}" data-precom2="{l.preco_m2 or ''}" data-desconto="{r.desconto_pct or 0:.4f}">
  <div class="card-foto">
    {foto_html}
    <span class="badge-foto badge-fonte-foto" title="Fonte: {l.fonte}">{fonte_emoji}</span>
    <span class="badge-foto badge-score-foto {_tier_score(r.score)}">⭐ {r.score:.0f}</span>
  </div>
  <div class="card-corpo">
    <div class="card-preco">{_fmt_brl(l.preco)}</div>
    <div class="card-titulo">{_esc(l.titulo)}</div>
    <div class="card-local">📍 {_esc(l.bairro)}, {_esc(l.cidade)}</div>
    {_montar_visto(l)}
    <div class="card-stats">
      <span>📐 {_fmt_m2(l.area)}</span>
      <span>🛏 {l.quartos if l.quartos is not None else '?'}q</span>
      <span>🚿 {l.banheiros if l.banheiros is not None else '?'}bh</span>
      <span>🚗 {l.vagas}</span>
    </div>
    <div class="card-stats secundario">
      <span>📊 {_fmt_brl(l.preco_m2)}/m²</span>
      <span>🏢 Cond: {_fmt_brl(l.condominio)}/mês</span>
      <span>🏛 IPTU: {_fmt_brl(l.iptu)}/ano</span>
    </div>
    {_montar_delta_bairro(r)}
    <details class="card-detalhes">
      <summary>📊 Pontuação e análise</summary>
      <div class="card-detalhes-corpo">{detalhes_html}</div>
    </details>
    <a class="card-link" href="{_esc(l.url)}" target="_blank" rel="noopener noreferrer">
      Ver anúncio ({l.fonte.upper()}) →
    </a>
    {_montar_similares(r.similares)}
  </div>
</article>
"""


def _montar_similares(similares: list) -> str:
    """Links dos anúncios parecidos do mesmo endereço (utils/agrupar.py)."""
    if not similares:
        return ""
    itens = "".join(
        f'<li><a href="{_esc(l.url)}" target="_blank" rel="noopener noreferrer">'
        f'{_fmt_brl(l.preco)} · {_fmt_m2(l.area)} · cond. {_fmt_brl(l.condominio)}</a></li>'
        for l in similares
    )
    plural = "anúncio parecido" if len(similares) == 1 else "anúncios parecidos"
    return (
        f'<details class="card-detalhes"><summary>🏢 Mais {len(similares)} {plural} no mesmo '
        f'endereço</summary><ul class="similares">{itens}</ul></details>'
    )


def _montar_delta_bairro(r: "ScoreResult") -> str:
    """
    Delta entre o preço/m² do anúncio e a mediana de venda real (ITBI)
    do bairro — refs[bairro_key]['compra_m2'], calculado no scorer
    (scorers/mercado.py:_calcular_metricas) e exposto via
    ScoreResult.desconto_pct/referencia_m2. Não é "preço médio" nem
    "preço máximo" (o Atlas não expõe isso, só a mediana) — só a
    mediana mesmo, mas é dado de venda real, não preço de anúncio.
    """
    if r.desconto_pct is None or not r.referencia_m2:
        return ""

    pct = r.desconto_pct * 100
    ref_txt = f"{_fmt_brl(r.referencia_m2)}/m²"

    if pct > 0.5:
        return f'<div class="card-delta delta-baixo">🟢 {pct:.0f}% abaixo da mediana do bairro ({ref_txt})</div>'
    if pct < -0.5:
        return f'<div class="card-delta delta-alto">🔴 {abs(pct):.0f}% acima da mediana do bairro ({ref_txt})</div>'
    return f'<div class="card-delta delta-neutro">⚖️ Na mediana do bairro ({ref_txt})</div>'


_FLIP_VEREDITO = {
    "bom_negocio":     ("🟢", "Bom negócio",     "flip-bom"),
    "margem_apertada": ("🟡", "Margem apertada", "flip-apertado"),
    "nao_compensa":    ("🔴", "Não compensa",    "flip-ruim"),
}


def _montar_flip(r: "ScoreResult") -> str:
    """
    Análise de flip (compra + reforma padrão média + venda) — ver
    scorers/flip.py. r.flip é None quando falta quartos, banheiros ou
    referência de bairro pra estimar com segurança; nesse caso não
    mostra a seção (mesma lógica de _montar_delta_bairro).
    """
    flip = r.flip
    if flip is None:
        return ""

    emoji, label, classe = _FLIP_VEREDITO.get(flip.veredito, ("⚪", flip.veredito, ""))
    pct_txt = f"{flip.margem_pct * 100:+.0f}%"
    meses_totais = flip.meses_reforma + flip.meses_venda

    return f"""<div class="flip-box {classe}">
      <div class="flip-titulo">🔨 Flip: {emoji} {label}</div>
      <div class="flip-linha">Reforma estimada ({flip.quartos}q, {flip.banheiros}bh): {_fmt_brl(flip.custo_reforma_estimado)}</div>
      <div class="flip-linha">Manutenção ({meses_totais:.0f} meses — cond+IPTU): {_fmt_brl(flip.custo_manutencao_estimado)}</div>
      <div class="flip-linha">Venda esperada (mediana do bairro): {_fmt_brl(flip.valor_venda_esperado)}</div>
      <div class="flip-linha"><b>Margem estimada: {_fmt_brl(flip.margem_estimada)} ({pct_txt})</b></div>
    </div>"""


def _montar_breakdown(breakdown: dict, criterios: dict = _CRITERIOS) -> str:
    if not breakdown:
        return ""
    linhas = []
    for chave, pts in breakdown.items():
        label, maximo = criterios.get(chave, (chave, None))
        max_txt = f"/{maximo}" if maximo is not None else ""
        linhas.append(f"<li><span>{_esc(label)}</span><span>{pts:.1f}{max_txt}</span></li>")
    return f'<ul class="breakdown">{"".join(linhas)}</ul>'


def _classe_alerta(texto: str) -> str:
    """
    scorers/leilao.py:_gerar_alertas mistura avisos de risco (🚨/⚠️,
    ex: ocupação desconhecida, dívidas) com confirmações positivas
    (🔑/ℹ️, ex: "Desocupado — confirmado pela fonte") na mesma lista —
    sem isso, o CSS pintaria a confirmação positiva de vermelho igual
    um alerta de perigo.
    """
    return "alerta-risco" if texto.startswith(("🚨", "⚠️")) else "alerta-info"


def _montar_card_leilao(r: "LeilaoScoreResult") -> str:
    l = r.listing
    fonte_label = _FONTE_LEILAO_LABEL.get(l.fonte, l.fonte.replace("_", " ").title())
    fonte_emoji = _FONTE_LEILAO_EMOJI.get(l.fonte, "🏛️")

    if l.foto:
        foto_html = f'<img src="{_esc(l.foto)}" alt="" loading="lazy">'
    else:
        foto_html = '<div class="sem-foto">sem foto</div>'

    sit_classe = {"Desocupado": "sit-ok", "Ocupado": "sit-risco"}.get(l.situacao, "sit-desconhecida")
    sit_emoji  = {"Desocupado": "✅", "Ocupado": "⚠️"}.get(l.situacao, "❓")

    just_html = "".join(f"<li>{_esc(j)}</li>" for j in r.justificativas)
    justificativas_html = f'<ul class="justificativas">{just_html}</ul>' if just_html else ""

    alertas_html = "".join(f'<li class="{_classe_alerta(a)}">{_esc(a)}</li>' for a in r.alertas)
    alertas_bloco = f'<ul class="alertas">{alertas_html}</ul>' if alertas_html else ""
    detalhes_html = _montar_breakdown(r.breakdown, _CRITERIOS_LEILAO) + justificativas_html

    return f"""<article class="card{' card-antigo' if l.visto_por_ultimo else ''}" data-score="{r.score}" data-preco="{l.preco or ''}" \
data-area="{l.area or ''}" data-precom2="">
  <div class="card-foto">
    {foto_html}
    <span class="badge-foto badge-fonte-foto" title="Fonte: {fonte_label}">{fonte_emoji}</span>
    <span class="badge-foto badge-score-foto {_tier_score(r.score)}">⭐ {r.score:.0f}</span>
  </div>
  <div class="card-corpo">
    <div class="card-preco">{_fmt_brl(l.preco)} <span class="fonte-badge">{_esc(fonte_label)}</span></div>
    <div class="card-titulo">{_esc(l.titulo)}</div>
    <div class="card-local">📍 {_esc(l.bairro)}, {_esc(l.cidade)}</div>
    {_montar_visto(l)}
    <div class="card-stats">
      <span>📐 {_fmt_m2(l.area)}</span>
      <span>🛏 {l.quartos if l.quartos is not None else '?'}q</span>
      <span>📉 {l.desconto_pct:.1f}% desconto</span>
    </div>
    <div class="card-stats secundario">
      <span>📋 Aval: {_fmt_brl(l.avaliacao)}</span>
      <span>{_esc(l.modalidade)}</span>
    </div>
    <div class="card-situacao {sit_classe}">{sit_emoji} {_esc(l.situacao)}</div>
    {alertas_bloco}
    <details class="card-detalhes">
      <summary>📊 Pontuação e análise</summary>
      <div class="card-detalhes-corpo">{detalhes_html}</div>
    </details>
    <a class="card-link" href="{_esc(l.url_edital)}" target="_blank" rel="noopener noreferrer">
      Ver edital ({_esc(fonte_label)}) →
    </a>
  </div>
</article>
"""


# ── Helpers ───────────────────────────────────────────────────

def _esc(s) -> str:
    return html.escape(str(s)) if s is not None else ""


def _fmt_brl(v) -> str:
    return f"R${v:,.0f}" if v else "—"


def _fmt_m2(v) -> str:
    return f"{v:.0f}m²" if v else "—"


def _tier_score(score: float) -> str:
    if score >= 80:
        return "tier-alto"
    if score >= 65:
        return "tier-medio"
    return "tier-base"


def _slugify(nome: str) -> str:
    """'São Paulo - Capital' → 'sao-paulo-capital' (id ASCII pro data-tab)."""
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ASCII", "ignore").decode("ascii")
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", sem_acento.lower())).strip("-") or "regiao"


# ── CSS / JS ──────────────────────────────────────────────────

_CSS = Path(__file__).with_name("dashboard.css").read_text(encoding="utf-8")
_JS  = Path(__file__).with_name("dashboard.js").read_text(encoding="utf-8")

# Roda no <head>, antes do <style> — aplica o tema salvo (se houver)
# no <html> ANTES da primeira pintura, pra não piscar claro->escuro.
_JS_TEMA_INICIAL = """
(function() {
  try {
    var salvo = localStorage.getItem('imovel-bot-tema');
    if (salvo) document.documentElement.setAttribute('data-theme', salvo);
  } catch (e) {}
})();
"""
