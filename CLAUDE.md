# imovel-bot (Domus): contexto para o Claude Code

Uso, configuração e critérios da nota estão no `README.md`. Aqui fica só o que
não dá para descobrir lendo o código. O histórico completo de bugs está no git
(`git show 1fd7f21:CLAUDE.md`).

## Usuário e objetivo

Pedro trabalha no Itaim Bibi, quer morar de 2 a 4 anos e depois alugar, com
orçamento de cerca de R$ 500 mil. Procura **distorção de mercado**, por isso a
referência de SP é ITBI e não preço de anúncio. Usa o app pelo celular.

## Mapa

```
main.py        coleta → memória → nota → dashboard (tier 1 mercado, tier 3 leilão)
scrapers/      uma fonte por arquivo; zap.py também faz VivaReal
scorers/       mercado.py, leilao.py, flip.py (compra, reforma, venda)
notifier/      dashboard.py + .css + .js → data/dashboard.html, arquivo único
utils/         bairro, memória de 7 dias, histórico, agrupamento, distância, texto
calibragem/    Atlas (SP) e mediana dos anúncios (interior)
pwa/           arquivos do app instalável
tests/         sem rede; cobre o que já quebrou
```

## Decisões do usuário (não reverter sem pedido)

- Sem Telegram. Sem agendamento da busca: só quando ele dispara.
- Repositório público, por causa do Pages gratuito.
- Preço até R$ 500 mil em SP; condomínio até R$ 1.500 (a fonte soma o IPTU).
- Leilão sem área mínima.
- Paraíso e Vila Clementino usam a referência de Vila Mariana.
- Datas curtas (`22/Set`), topo enxuto, botão de rodar flutuante.

## Não fazer

- **Não contornar o bloqueio do Cloudflare** (OLX, ZAP, VivaReal e Caixa dão 403
  no GitHub Actions). É bloqueio por IP de datacenter. Caminhos aceitos: coletar
  no PC do usuário ou runner próprio, ainda sem decisão dele.
- **Não renomear** `GITHUB_REPO`, `rodar-bot.yml` nem as chaves `imovel-bot-*` do
  localStorage: apagaria o token salvo no celular.
- Nunca pedir nem manipular o token. 401 no botão significa token vencido.
- Não editar `config.yaml` por código nem `referencias_calibradas.yaml` à mão.

## Armadilhas

- **Bairro**: nomes se repetem. `utils/bairro.py` rejeita prefixos ("Jardim
  Paraíso") e homônimos ("Paraíso do Morumbi"); novo homônimo entra na lista.
- **Cidade**: só entra anúncio da cidade da aba. A OLX devolve o estado inteiro
  nos slugs de SP e Campinas; o QuintoAndar mistura Americana com Piracicaba.
- **QuintoAndar**: a API ignora filtro de bairro e recusa paginar além de 1.000,
  daí as caixas em `areas` e a divisão automática. Anúncio de parceiro
  (`CLASSIFIED`) tem outro endereço de página e outra pasta de foto.
- **ZAP**: a ordem muda a cada consulta (~40% de repetição), por isso a memória.
- **Caixa**: não informa ocupação, nem no edital; vira alerta, não filtro.
- **Resale**: nunca mandar `order`; paginar por `page`; pausar entre chamadas.
- **Painel Fontes**: só mostra o que o scraper loga como `ERROR`.
- **Cache do Actions**: precisa do banco e dos dois `_dash_cache_*.html`; sem
  eles, rodar um tier apaga a aba do outro.
- **Histórico**: cada anúncio conta uma vez, senão a mediana distorce.

## Pendências

- Coleta no PC do usuário, para recuperar OLX, ZAP, VivaReal e Caixa.
- ZAP por bairro: a URL funciona para Moema e Pinheiros, 404 nos demais testados.
- `aluguel_m2` é de ago/2026 e está abaixo do pedido atual.
- A API do QuintoAndar sem `fields` traz `dejavuid`, o id do mesmo imóvel entre
  anunciantes: agruparia melhor que `utils/agrupar.py`.
