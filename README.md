# Estatísticas do Recreio — coletor do Disqus

Este diretório é um projeto independente: publique **somente seu conteúdo** em um repositório dedicado,
por exemplo `recreio-estatisticas`. Não é necessário publicar o tema, backups do Blogger ou dados de posts.
Ativado em **11/12/2026** em [douglasfnascimento/recreio-estatisticas](https://github.com/douglasfnascimento/recreio-estatisticas).
A primeira coleta real e publicação foram concluídas com sucesso; workflow ativo a cada aproximadamente 30 minutos.
JSON: <https://douglasfnascimento.github.io/recreio-estatisticas/stats.json>.
Conectado somente ao [blog de teste](https://recreiotest.blogspot.com/p/estatisticas.html); o blog real não foi alterado.
Os passos abaixo servem para manutenção ou instalação em outro repositório.

## Como funciona

GitHub Actions consulta o fórum `recreio`, calcula o movimento dos últimos sete dias e publica `stats.json`
no GitHub Pages. O Blogger lê esse arquivo público. Nenhuma chave vai para o tema ou para o JSON.
O ranking histórico da lateral e da página completa usa o widget público do Disqus e funciona independentemente deste coletor.

## 1. Registrar uma aplicação no Disqus

1. Entre em <https://disqus.com/api/applications/> com a conta proprietária do fórum Recreio.
2. Escolha registrar uma aplicação. Nome sugerido: **Estatísticas do Recreio**. Descrição:
   **Consulta de comentários públicos aprovados para gerar estatísticas agregadas do blog Recreio.**
   Website: `https://recreiobr.blogspot.com/`.
3. Use acesso de leitura quando houver escolha. Este projeto usa somente GET; não precisa de SSO,
   escrita, moderação nem login dos leitores. Se houver termos, permissões adicionais ou oferta paga,
   revise antes de confirmar. Não é preciso contratar acesso ilimitado para experimentar a coleta.
4. Na aplicação, localize **Secret Key**. Guarde-a no GitHub Secret abaixo; não cole em posts, XML,
   commits ou conversas. O registro de uma aplicação e a disponibilidade da API devem ser confirmados
   na sua conta; não presumimos que já estejam liberados.

O Disqus orienta usar a conta atual do proprietário; aplicações não podem ser transferidas entre contas.
Veja o [guia oficial de registro](https://help.disqus.com/en/articles/1717083-how-to-create-an-api-application).
A API aceita chave pública ou secreta para [forums/listPosts](https://disqus.com/api/docs/forums/listPosts/).
Este workflow usa a secreta apenas no servidor.

## 2. Preparar o GitHub

1. Crie um repositório dedicado e envie o conteúdo desta pasta para a raiz, incluindo `.github/` e `fixtures/`.
   Para GitHub Free, o Pages exige repositório público; o código e os agregados serão públicos.
2. Abra **Settings → Secrets and variables → Actions → New repository secret**.
   Nome: `DISQUS_API_SECRET`. Valor: Secret Key da aplicação Disqus.
3. Opcional: em **Variables**, crie `DISQUS_FORUM=recreio`; sem ela, esse já é o padrão.
4. Abra **Settings → Pages → Build and deployment → Source → GitHub Actions**.
5. Em **Actions → Atualizar estatísticas do Recreio → Run workflow**, execute uma vez.
6. Confira os dois jobs verdes e a URL exibida em **github-pages**. Abra `stats.json` nessa URL.
   Não publique a fixture como se fosse coleta real.

O arquivo `.github/workflows/publish.yml` agenda execuções nos minutos 17 e 47 de cada hora, em UTC.
Agendamentos do GitHub podem atrasar; não são garantia de atualização pontual. O arquivo informa a data
real da coleta. Se um job falhar, a publicação anterior permanece disponível.
A fonte Pages deve ser configurada antes da primeira publicação, conforme a
[documentação oficial](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site).

## 3. Conectar ao Blogger

No blog **de teste**, abra **Layout → Config** e altere apenas:

```text
STATS_JSON_URL=https://douglasfnascimento.github.io/recreio-estatisticas/stats.json
```

Use a URL realmente fornecida pelo Pages. Não cole chaves nesse gadget. Abra a página Estatísticas e
confira também a coluna semanal da Home. O cache dura cinco minutos. A conexão deve funcionar por
HTTPS e CORS sem cookies. Só depois de validar se deve repetir a configuração no blog real.

## O que cada métrica significa

- **Comentários na semana:** comentários aprovados criados na janela móvel de sete dias, incluindo
  anônimos. Comentários pendentes, spam e excluídos são desconsiderados.
- **Comentaristas ativos:** quantidade de IDs de usuários registrados distintos nessa janela.
  Anônimos sem ID individual não entram nessa contagem nem no Hall; não usamos e-mail/IP para identificá-los.
- **Thread mais longa:** discussão que recebeu mais comentários **dentro dessa janela**, não seu total histórico.
- **Horário nobre:** hora com mais comentários, somando os sete dias, em `America/Fortaleza`.
  O gráfico agrupa em doze faixas de duas horas; empates de hora usam a primeira hora.
- **Hall da fama:** até vinte usuários registrados com mais comentários nessa janela, incluindo moderadores.
  Homônimos são separados por ID; podem aparecer com o mesmo nome público.

IDs deduplicam comentários durante a paginação por cursor. Datas da API sem offset são tratadas como UTC;
é necessário comparar uma amostra real com os horários exibidos no Disqus antes da ativação definitiva.
A leitura da API não é um retrato transacional: aprovação/exclusão durante a coleta pode aparecer só na
próxima execução. Nenhuma thread, URL, identificador ou configuração do embed é alterada.

## Contrato e proteção de dados

Produz o contrato `schemaVersion: 1` descrito no README principal: `updatedAt`, `timezone`, `totals`,
`byHour` (12 valores) e `topCommenters` (até 20 pessoas, com `name`, `comments` e os opcionais `profileUrl`/`avatar`). Acrescenta `window` com `startAt`, `endAt`, `days: 7` e
`kind: rolling`; o tema ignora extensões desconhecidas. Um teste explícito com fixture acrescenta
`demo: true`, que a página identifica como demonstração.

Só são gravados totais, nomes públicos, URLs de perfil e avatares dos vinte primeiros e título/URL da discussão vencedora.
Respostas brutas, mensagens, e-mails, IPs, IDs dos usuários e chave não são persistidos nem impressos.
Erros não imprimem a URL da requisição. O JSON público contém somente os agregados necessários.

A API é consultada com `forums/listPosts`, `since`, `order=asc`, `include=approved`, `related=thread`,
`limit=100` e o cursor retornado; `threads/details` completa o título se necessário. Limites por execução:
300 páginas (30 mil comentários) e 400 tentativas HTTP, incluindo retries. Se esses limites forem
atingidos, o job falha sem publicar um resultado parcial. O limite padrão documentado da API é de
1.000 requisições por hora; confira o limite efetivo da sua aplicação e eventuais outros consumidores.

## Testar localmente, sem chave

Requer Python 3.11+; não instala bibliotecas:

```sh
cd stats-collector
python3 -m unittest -v test_stats.py
python3 generate_stats.py --fixture fixtures/comments.json --output /tmp/recreio-stats-demo/stats.json
```

A fixture é explicitamente fictícia. Nunca é usada como fallback de uma falha da API.
Para coleta real manual, forneça `DISQUS_API_SECRET` pelo ambiente de forma segura e execute
`python3 generate_stats.py`. Evite escrever a chave literalmente no histórico do terminal.
O workflow é a forma recomendada de execução contínua.

## VERIFICAR antes de considerar ativo

- [x] Aplicação e chave disponíveis na conta proprietária do fórum, com acesso padrão Read only.
- [x] Primeira coleta real completa: execução 48790094309, 5.204 comentários, 22 participantes e 20 perfis no ranking.
- [ ] Comparar uma amostra de comentários/horários e os totais com o Disqus.
- [x] Publicação Pages, HTTP 200, CORS e leitura real no blog de teste.
- [ ] Segunda execução agendada atualiza `updatedAt` e preserva a chave fora dos artefatos.
- [ ] Definições de semana móvel e exclusão de anônimos do Hall aprovadas editorialmente.
