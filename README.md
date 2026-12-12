# Estatísticas do Recreio — coletor do Disqus

Repositório: <https://github.com/douglasfnascimento/recreio-estatisticas>.
JSON público: <https://douglasfnascimento.github.io/recreio-estatisticas/stats.json>.
Conectado ao [blog de teste](https://recreiotest.blogspot.com/p/estatisticas.html).
O tema e os backups não fazem parte deste repositório. Nenhum segredo deve ser enviado em commits.

## Períodos e rankings

- **Semana:** últimos 7 dias; **mês:** últimos 30; **ano:** últimos 365. São janelas móveis, não meses/anos civis.
- Os comentários contam pela data em que foram publicados, inclusive se estiverem em uma postagem antiga.
- Participantes ativos e Hall usam IDs de usuários registrados distintos, incluindo moderadores.
  Anônimos entram no total de comentários, sem tentar identificá-los por e-mail/IP.
- Os Halls apresentam até **15 pessoas**; a lateral do tema continua com cinco da semana e cinco do histórico.
- `topThreads`: até 15 discussões com mais comentários em cada período. O tema mostra as cinco primeiras.
- **Todos os tempos:** pagina todas as discussões públicas abertas/fechadas do fórum com `forums/listThreads`
  e ordena pelo campo `posts` informado pelo Disqus. Não filtra pela data de criação da postagem.
  Os totais históricos seguem os contadores do serviço. Não inferimos o número de participantes distintos
  a partir do ranking; `activeCommenters` é `null` nesse período e seu cartão não aparece.
- O Hall histórico de pessoas continua usando o widget público do Disqus, separado do coletor. Na consulta
  real o pedido de vinte devolveu quinze pessoas; a interface limita todos os Halls a quinze.

## Como funciona a preparação do ano

`period_stats.py` mantém um índice SQLite mínimo em `.state/periods-v3.sqlite`. Consulta comentários aprovados,
sem escrever/moderar nada no Disqus. O primeiro carregamento lê em ordem crescente a partir do início de cada janela,
limitado a 300 páginas de 100 e oito minutos de preparação por execução. O cursor e o progresso ficam salvos em **GitHub Actions Cache**.
As próximas execuções retomam essa leitura. A ordem é ascendente a partir do início da janela;
`scannedThroughAt` indica a data já alcançada. O cache v3 separa os cursores de mês e ano e guarda o total de `likes` (upvotes) de cada comentário. Não é necessário contratar outro servidor.

A semana é relida completamente em cada execução para incluir comentários novos e reconciliar exclusões
recentes. O cache deduplica por ID. Assim que a leitura alcança a faixa recente já coberta por inteiro, esse período passa
a `ready`. Antes disso, o JSON marca `collecting`, com `scannedThroughAt`, **sem publicar contagens parciais
como se estivessem completas**. O tema exibe uma mensagem e a data alcançada. O tempo da carga inicial
depende do volume, da latência e da cota; o ano pode precisar de várias execuções.

Se a coleta ficar mais de sete dias sem atualização válida, as janelas antigas são invalidadas e
preparadas novamente para não deixar um intervalo sem cobertura.

O índice conserva IDs públicos de comentário/autor/discussão, datas, contagem de upvotes (`likes`) e metadados públicos de perfil e
postagem. Isso permite deduplicação e cálculos das três janelas. Não guarda mensagens, e-mails, IPs,
tokens ou respostas brutas; o texto público dos 10 comentários com mais upvotes de cada período pronto é buscado na hora via `posts/details` apenas para esses vencedores. Comentários anteriores à janela anual são removidos; perfis sem comentários
retidos também. O banco é cache de execução, **não** vai para o Pages nem para o Git.
Como o repositório é público, seu cache não é um cofre de dados: só contém esse índice público mínimo.

A semana reflete a nova leitura; alterações de moderação anteriores aos sete dias já indexados só entram
quando esse trecho for reconstruído. A API não oferece snapshot transacional. Cache removido/expirado
provoca nova preparação, com indicação visível; não faz o sistema estimar os dados faltantes.

## Execução e limites

`.github/workflows/publish.yml` roda nos minutos 17 e 47 de cada hora (UTC), aproximadamente a cada 30 min.
Horários podem atrasar. O coletor mantém limite de **400 tentativas HTTP por execução**, incluindo retries;
a preparação reserva margem e continua depois. O limite padrão documentado do Disqus é de 1.000/h;
outros consumidores da mesma aplicação também contam. Evite disparar várias cargas manuais seguidas.
Falhas na leitura principal preservam a publicação anterior. Uma pausa transitória por rede/cota durante
a preparação mantém os períodos completos e deixa os restantes como `collecting`; o progresso validado do índice é salvo mesmo se o job falhar.

Apenas `public/` é enviado a GitHub Pages. A chave vem de `DISQUS_API_SECRET` no ambiente do job e nunca
entra no índice ou no JSON. Não há execução com Secret em eventos de pull requests.

## Instalar em outro repositório ou manter este

1. Copie o conteúdo deste diretório, incluindo `.github/` e `fixtures/`, para um repositório dedicado.
2. Em <https://disqus.com/api/applications/>, registre uma aplicação com a conta dona do fórum.
   Em Settings, configure **Default Access → Read only**. Não é necessário SSO nem permissão de moderação.
3. GitHub → **Settings → Secrets and variables → Actions → New repository secret**:
   nome `DISQUS_API_SECRET`, valor Secret Key da aplicação. Não coloque essa chave no tema ou em conversas.
4. A variável opcional `DISQUS_FORUM` tem padrão `recreio`.
5. **Settings → Pages → Source → GitHub Actions**. Execute o workflow uma vez em Actions.
6. Após um deploy verde, confira o JSON e configure no **blog de teste → Layout → Config**:

```text
STATS_JSON_URL=https://douglasfnascimento.github.io/recreio-estatisticas/stats.json
```

Use o endereço do seu Pages se for outro repositório. O tema lê por HTTPS/CORS sem cookies e mantém cache
por cinco minutos. Ao restaurar o XML do Blogger, confira Config: observamos a URL voltar a ficar vazia
durante uma restauração; reaplique os valores registrados. Não altere o blog real antes da validação.

## Contrato v1 e extensão de períodos

A raiz continua com `schemaVersion: 1`, `updatedAt`, `timezone`, `window`, `totals`, `byHour`,
`topCommenters`, `topThreads`, `topUpvotedAuthors` e `topComments` da **semana**, para manter compatibilidade com a lateral e versões anteriores.
`byHour`/`peakHour` são mantidos por compatibilidade, mas não são mais exibidos pelo tema.

A extensão `periods` contém `week`, `month`, `year` e `all`. Cada período pronto contém `totals`, `topThreads` (15), `topCommenters` (15) e, em semana/mês/ano, `topUpvotedAuthors` (até 15 pessoas com mais upvotes somados) e `topComments` (até 10 comentários com mais upvotes, com texto limpo, autor, data e link):

```json
{
  "status": "ready",
  "updatedAt": "2026-12-11T13:14:58Z",
  "window": { "startAt": "ISO-8601", "endAt": "ISO-8601", "days": 30, "kind": "rolling" },
  "totals": {
    "comments": 0, "activeCommenters": 0, "activeThreads": 0,
    "longestThread": { "title": "", "url": "", "comments": 0 }
  },
  "topThreads": [{ "title": "Título público", "url": "https://exemplo.com/post", "comments": 0 }],
  "topCommenters": [{ "name": "Nome público", "comments": 0, "profileUrl": "https://disqus.com/by/exemplo/", "avatar": "https://c.disquscdn.com/exemplo.jpg" }]
}
```

No histórico: `window.kind=all`, `days/startAt=null`, `activeCommenters=null` e não há `topCommenters`
nesse período, pois o Hall histórico vem do widget público. Um período em preparação só publica:

```json
{ "status": "collecting", "scannedThroughAt": "2026-07-01T00:00:00Z", "window": { "days": 365, "kind": "rolling" } }
```

Campos adicionais são ignorados. O tema valida números, URLs e tipos e insere textos com `textContent`.

## Testes locais, sem chave

Python 3.11+, biblioteca padrão:

```sh
python3 -m unittest discover -v -p 'test_*.py'
```

26 testes cobrem o contrato semanal legado, janelas, retomada por cursor, deduplicação, moderação,
rollback de leitura incompleta, ausência de conteúdo privado no índice e preparação sem números parciais.
O antigo `generate_stats.py --fixture fixtures/comments.json` continua disponível para teste explícito;
fixtures nunca são fallback de uma falha de coleta real.

## Referências e VERIFICAR

Publicação conferida em **11/12/2026, 10:54:15 (America/Fortaleza)**: semana pronta com 5.221 comentários,
22 participantes e três publicações; mês pronto com 21.393 comentários, 27 participantes e oito publicações;
histórico pronto com 2.907.342 comentários em 2.723 discussões com comentários. O ano está `collecting`,
com leitura até 21/12/2025 02:58:31 UTC, sem publicar totais parciais. A execução
[48796653654](https://github.com/douglasfnascimento/recreio-estatisticas/actions/runs/48796653654)
confirmou restauração e gravação do cache v2. O Pages mantém cache HTTP de dez minutos; além do cache
local de cinco minutos do tema, isso pode adiar a visualização de uma atualização recente.

- [forums/listPosts](https://disqus.com/api/docs/forums/listPosts/) — data, aprovação, cursor e até 100 itens.
- [forums/listThreads](https://disqus.com/api/docs/forums/listThreads/) — todas as discussões e contadores públicos.
- [threads/listPopular](https://disqus.com/api/docs/threads/listPopular/) — não atende ao ano: intervalos até 90 dias.
- [GitHub Actions Cache](https://github.com/actions/cache) — cache retomável; pode ser removido/expirar.
- [Registro de aplicação](https://help.disqus.com/en/articles/1717083-how-to-create-an-api-application).

Verificar: primeira execução disparada pelo cron, conclusão da carga anual, destinos de URLs históricas
no domínio antigo e comparação editorial de uma amostra de datas/contagens com o Disqus. Confira o estado `ready/collecting`
no JSON antes de considerar um período completo. Datas da API sem offset são tratadas como UTC.

## Revisão: quinze pessoas aclamadas

`topUpvotedAuthors` agora inclui até quinze pessoas por período, ordenadas pela soma de curtidas dos comentários daquele recorte. `topComments` continua sendo coletado e publicado para uso futuro, embora o tema tenha retirado sua exibição. Nenhuma mudança de banco, credenciais, janelas ou identidade de threads.
