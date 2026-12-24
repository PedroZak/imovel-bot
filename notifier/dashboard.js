function mostrarTier(slug) {
  document.querySelectorAll('.tier-panel').forEach(function(p) {
    p.style.display = (p.dataset.tier === slug) ? 'block' : 'none';
  });
  document.querySelectorAll('.tier-btn').forEach(function(b) {
    b.classList.toggle('active', b.dataset.tier === slug);
  });
}

function mostrarTab(slug) {
  document.querySelectorAll('.tab-panel').forEach(function(p) {
    p.style.display = (p.dataset.tab === slug) ? 'grid' : 'none';
  });
  document.querySelectorAll('.tab-btn').forEach(function(b) {
    b.classList.toggle('active', b.dataset.tab === slug);
  });
}

var _ORDENS = {
  'score-desc':  ['score', -1], 'score-asc':   ['score', 1],
  'preco-asc':   ['preco', 1],  'preco-desc':  ['preco', -1],
  'area-desc':   ['area', -1],  'area-asc':    ['area', 1],
  'distancia-asc': ['distancia', 1],
  'precom2-asc': ['precom2', 1], 'precom2-desc': ['precom2', -1],
};

// Só os primeiros de cada aba aparecem; "Mostrar mais" libera outro tanto.
var POR_PAGINA = 20;

function mostrarMais(btn) {
  var painel = btn.closest('.tab-panel');
  painel.dataset.limite = (parseInt(painel.dataset.limite, 10) || POR_PAGINA) + POR_PAGINA;
  aplicarFiltros();
}

// Mudou filtro ou ordem: volta pro topo da lista.
function atualizar() {
  document.querySelectorAll('.tab-panel').forEach(function(p) { p.dataset.limite = POR_PAGINA; });
  aplicarFiltros();
}

function aplicarFiltros() {
  if (!document.getElementById('preco-min')) return;
  var precoMin = parseFloat(document.getElementById('preco-min').value);
  var precoMax = parseFloat(document.getElementById('preco-max').value);
  var areaMin  = parseFloat(document.getElementById('area-min').value);
  var areaMax  = parseFloat(document.getElementById('area-max').value);
  var distMax  = parseFloat(document.getElementById('distancia-max').value);
  var ordem    = _ORDENS[document.getElementById('ordenar').value] || _ORDENS['score-desc'];

  var ativos = [precoMin, precoMax, areaMin, areaMax, distMax].filter(function(v) { return !isNaN(v); }).length;
  var badge = document.getElementById('filtros-badge');
  if (badge) {
    badge.textContent = ativos;
    badge.hidden = ativos === 0;
  }

  document.querySelectorAll('.tab-panel').forEach(function(painel) {
    var cards = Array.prototype.slice.call(painel.querySelectorAll('.card'));

    cards.forEach(function(card) {
      var preco = parseFloat(card.dataset.preco);
      var area  = parseFloat(card.dataset.area);
      var visivel = true;
      if (!isNaN(precoMin) && preco < precoMin) visivel = false;
      if (!isNaN(precoMax) && preco > precoMax) visivel = false;
      if (!isNaN(areaMin)  && area  < areaMin)  visivel = false;
      if (!isNaN(areaMax)  && area  > areaMax)  visivel = false;
      // Card sem distância conhecida (interior, OLX, ZAP) não é escondido.
      if (!isNaN(distMax) && parseFloat(card.dataset.distancia) > distMax) visivel = false;
      card.dataset.passa = visivel ? '1' : '';
    });

    cards.sort(function(a, b) {
      var va = parseFloat(a.dataset[ordem[0]] || Infinity);
      var vb = parseFloat(b.dataset[ordem[0]] || Infinity);
      if (va === vb) va = vb = 0;  // Infinity - Infinity daria NaN
      return (va - vb) * ordem[1]
        || (parseFloat(b.dataset.desconto) || 0) - (parseFloat(a.dataset.desconto) || 0);
    });

    var limite = parseInt(painel.dataset.limite, 10) || POR_PAGINA;
    var total = 0;
    cards.forEach(function(card) {
      if (card.dataset.passa) total++;
      card.style.display = (card.dataset.passa && total <= limite) ? '' : 'none';
      painel.appendChild(card);
    });
    var mais = painel.querySelector('.mais');
    if (mais) {
      painel.appendChild(mais);
      mais.querySelector('.mais-txt').textContent = total
        ? 'Mostrando ' + Math.min(limite, total) + ' de ' + total
        : 'Nenhum imóvel com esses filtros';
      mais.querySelector('button').style.display = total > limite ? '' : 'none';
    }
  });
}

function limparFiltros() {
  document.getElementById('preco-min').value = '';
  document.getElementById('preco-max').value = '';
  document.getElementById('area-min').value = '';
  document.getElementById('area-max').value = '';
  document.getElementById('distancia-max').value = '';
  document.getElementById('ordenar').value = 'score-desc';
  atualizar();
}

function alternarTema() {
  var atual = document.documentElement.getAttribute('data-theme');
  var escuroAgora = atual === 'dark'
    || (!atual && window.matchMedia('(prefers-color-scheme: dark)').matches);
  var novo = escuroAgora ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', novo);
  try { localStorage.setItem('imovel-bot-tema', novo); } catch (e) {}
  atualizarIconeTema();
}

function atualizarIconeTema() {
  var btn = document.getElementById('theme-toggle');
  if (!btn) return;
  var atual = document.documentElement.getAttribute('data-theme');
  var escuro = atual === 'dark'
    || (!atual && window.matchMedia('(prefers-color-scheme: dark)').matches);
  btn.textContent = escuro ? '☀️' : '🌙';
}

atualizarIconeTema();
atualizar();

// ── Controle remoto (dispara o workflow do GitHub Actions do celular) ──
// Repositório é público — o nome não é segredo. O que protege o disparo
// é o token (PAT) do próprio usuário, colado só uma vez e guardado só
// no localStorage deste navegador (nunca embutido nesta página).
var GITHUB_REPO     = 'PedroZak/imovel-bot';
var GITHUB_WORKFLOW = 'rodar-bot.yml';

function abrirConfig() {
  try {
    document.getElementById('cfg-token').value = localStorage.getItem('imovel-bot-pat') || '';
    document.getElementById('cfg-tier').value = localStorage.getItem('imovel-bot-tier') || '1';
  } catch (e) {}
  document.getElementById('modal-config').style.display = 'flex';
}

function fecharConfig() {
  document.getElementById('modal-config').style.display = 'none';
}

function salvarConfig() {
  var token = document.getElementById('cfg-token').value.trim();
  var tier  = document.getElementById('cfg-tier').value;
  try {
    if (token) localStorage.setItem('imovel-bot-pat', token);
    localStorage.setItem('imovel-bot-tier', tier);
  } catch (e) {}
  fecharConfig();
}

function rodarAgora() {
  var token = null;
  try { token = localStorage.getItem('imovel-bot-pat'); } catch (e) {}
  if (!token) { abrirConfig(); return; }

  var tier = '1';
  try { tier = localStorage.getItem('imovel-bot-tier') || '1'; } catch (e) {}

  var btn = document.getElementById('btn-rodar');
  btn.disabled = true;
  var textoOriginal = btn.textContent;
  btn.textContent = '⏳';

  fetch('https://api.github.com/repos/' + GITHUB_REPO + '/actions/workflows/' + GITHUB_WORKFLOW + '/dispatches', {
    method: 'POST',
    headers: {
      'Authorization': 'Bearer ' + token,
      'Accept': 'application/vnd.github+json',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      ref: 'main',
      inputs: { tier: tier },
    }),
  }).then(function(res) {
    if (res.status === 204) {
      btn.textContent = '✅';
      setTimeout(function() { window.open('https://github.com/' + GITHUB_REPO + '/actions', '_blank'); }, 500);
    } else {
      return res.text().then(function(txt) {
        var err = new Error(res.status + ': ' + txt);
        err.status = res.status;
        throw err;
      });
    }
  }).catch(function(e) {
    btn.textContent = '❌';
    if (e.status === 401) {
      // 401 "Bad credentials" = o GitHub não reconhece o token: expirou
      // (token fine-grained sempre tem validade) ou foi revogado. Não adianta
      // tentar de novo — abre a tela pra colar um novo.
      alert('O token do GitHub não vale mais (erro 401): provavelmente expirou ou foi revogado.\n\nNa próxima tela, toque em "Gerar token no GitHub" e cole o novo token.');
      abrirConfig();
      document.getElementById('cfg-token').value = '';
    } else if (e.status === 403 || e.status === 404) {
      // Token válido mas sem acesso a este repositório/workflow.
      alert('O token foi aceito, mas não tem permissão para rodar o workflow (erro ' + e.status + ').\n\nConfira se ele é do repositório ' + GITHUB_REPO + ' e tem "Actions: Read and write".');
      abrirConfig();
    } else {
      alert('Falha ao disparar: ' + e.message);
    }
  }).finally(function() {
    setTimeout(function() { btn.disabled = false; btn.textContent = textoOriginal; }, 4000);
  });
}
