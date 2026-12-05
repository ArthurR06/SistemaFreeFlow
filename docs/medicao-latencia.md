# Guia de medição da latência do SistemaFreeFlow

## Objetivo

Medir, sem alterar regras de negócio, o intervalo entre a leitura de uma tag RFID no ESP32 e a disponibilização do evento na tela de monitoramento da concessionária. A instrumentação também registra tempos intermediários para ajudar a localizar gargalos.

A instrumentação é somente observacional:
- não altera o critério de duplicidade de 30 segundos;
- não altera a classificação da IA;
- não altera a geração de cobranças;
- não cria tabelas ou colunas no banco;
- não muda o intervalo de atualização do dashboard.

## 1. O que será medido

| Indicador / log | O que representa |
|---|---|
| `LATENCIA_POST_MS` | Duração da chamada HTTP POST observada pelo ESP32, incluindo conexão, rede, processamento remoto e resposta |
| `LATENCIA_CAPTURA_ATE_RESPOSTA_MS` | Tempo do fim da leitura RFID até o retorno da chamada HTTP ao ESP32 |
| `LATENCIA_DB_CRIAR_EVENTO` | Duração da rotina inicial de criação/persistência do evento no backend |
| `LATENCIA_EVENTO` | Tempos das etapas do endpoint: persistência inicial, análise, finalização da cobrança e duração do handler |
| `Tempo da IA` | Tempo da inferência do Isolation Forest, quando acionado |
| `Tempo total da análise` | Duração da rotina de análise, incluindo consultas, classificação e gravação das alterações |
| `LATENCIA_HTTP` em `POST /evento` | Duração da requisição de passagem medida pelo middleware do backend |
| `Server-Timing` em `GET /dashboard-data` | Duração do processamento da consulta do dashboard no backend, enviada no cabeçalho HTTP e lida pelo navegador sem gerar log periódico |
| `[LATENCIA_FREEFLOW]` no navegador | Dados do evento, diferença entre captura e recebimento/processamento e tempo entre captura e exibição na tela |
| `consulta_dashboard_ms` | Tempo observado pelo navegador para solicitar e receber os dados do dashboard, incluindo leitura do corpo JSON |
| `render_dashboard_ms` | Tempo aproximado até o navegador concluir a renderização após receber os dados |

**Importante:** `LATENCIA_POST_MS` não é tempo de rede puro. Ele engloba a comunicação e o processamento remoto até a resposta. A diferença entre o tempo observado no ESP32 e os registros do backend ajuda a estimar o custo externo de comunicação/plataforma, mas não separa perfeitamente cada trecho da rede.

## 2. Preparar o notebook

1. Conecte o notebook à internet que será usada durante o ensaio.
2. No Windows, abra **Configurações → Hora e idioma → Data e hora**.
3. Ative **Definir horário automaticamente** e selecione **Sincronizar agora**.
4. Não altere o relógio durante a medição.
5. Use a mesma rede Wi-Fi e a mesma infraestrutura publicada em produção durante toda a série.

O ESP32 sincroniza o relógio por NTP. O notebook e o ESP32 precisam estar com os relógios sincronizados porque a latência captura→tela compara o horário UTC enviado pelo ESP32 com o relógio do navegador.

## 3. Atualizar o firmware do ESP32

1. Obtenha a versão mais recente do repositório após a integração da alteração.
2. Abra o arquivo `scripts/esp32/esp32.ino` na Arduino IDE.
3. Mantenha o arquivo local `scripts/esp32/secrets.h` com as configurações que já eram utilizadas. Não publique nem compartilhe esse arquivo.
4. Selecione a placa ESP32 e a porta serial corretas.
5. Clique em **Carregar** para gravar o firmware atualizado.
6. Abra o **Monitor Serial** em **115200 baud**.
7. Aguarde a conexão Wi-Fi e a sincronização NTP.

Em uma passagem válida, o Monitor Serial deve apresentar:
- `Tag detectada na FAIXA...`
- `CAPTURA_UTC: AAAA-MM-DDTHH:MM:SS.mmmZ`
- `LATENCIA_POST_MS=...`
- `LATENCIA_CAPTURA_ATE_RESPOSTA_MS=...`
- `HTTP: 200`

O timestamp deve conter milissegundos e terminar em `Z`, indicando UTC. Se aparecer mensagem de horário NTP indisponível, não utilize aquela passagem na amostra.

## 4. Preparar o navegador

1. Abra o portal de gestão: https://gestao-free-flow.vercel.app/admin/login
2. Entre com a conta administrativa normalmente utilizada.
3. Abra a página de monitoramento de passagens.
4. Pressione **F12** para abrir as Ferramentas do desenvolvedor.
5. Selecione a aba **Console**.
6. Ative **Preserve log** (preservar registro), se a opção estiver disponível.
7. Aguarde alguns segundos para a primeira carga do dashboard terminar.
8. Não limpe o Console depois de iniciar as medições.

A primeira carga é intencionalmente ignorada pela instrumentação, para que eventos antigos que já estavam no banco não sejam confundidos com eventos recém-capturados.

A cada evento novo identificado no dashboard, procure uma linha iniciada por `[LATENCIA_FREEFLOW]`. Ela inclui:
- `event_id`: identificador do evento;
- `captura_utc`: instante de captura enviado pelo ESP32;
- `recebido_em_utc`: instante em que o backend marcou o recebimento;
- `processado_em_utc`: instante em que a análise marcou o processamento;
- `captura_ate_recebimento_ms`;
- `recebimento_ate_processamento_ms`;
- `captura_ate_exibicao_ms`;
- `consulta_dashboard_ms`;
- `render_dashboard_ms`;
- `intervalo_atualizacao_configurado_ms`.

O valor mais importante para a latência total percebida é `captura_ate_exibicao_ms`.

## 5. Coletar os logs do backend

No painel da Vercel:
1. Abra o projeto `sistema-free-flow`.
2. Entre em **Logs** ou **Runtime Logs**.
3. Selecione o ambiente de produção e o período do experimento.
4. Pesquise por `LATENCIA_`.
5. Preserve os registros correspondentes aos IDs de evento que aparecem em `[LATENCIA_FREEFLOW]`.

Os principais registros são:
- `LATENCIA_DB_CRIAR_EVENTO`;
- `LATENCIA_EVENTO`;
- `LATENCIA_HTTP` com rota `/evento`;
- cabeçalho `Server-Timing` com a duração do endpoint `/dashboard-data`, registrado no objeto do navegador;
- `Tempo da IA`;
- `Tempo total da análise`.

Use o `event_id` para correlacionar os registros do backend com os eventos exibidos no navegador. Para a requisição de dashboard, correlacione pelo horário aproximado da consulta.

## 6. Executar o protocolo experimental

### Aquecimento
1. Com o sistema ligado, faça cinco passagens iniciais.
2. Confirme que os eventos chegam ao portal e que os logs de medição aparecem.
3. Não inclua essas cinco passagens nos cálculos principais.

### Amostra principal
1. Faça 50 passagens válidas.
2. Aguarde o evento aparecer na tabela antes de iniciar a próxima leitura.
3. Utilize preferencialmente duas tags RFID alternadas.
4. Não repita a mesma tag em intervalo inferior a 30 segundos: isso acionaria a regra de duplicidade e mudaria o caminho de processamento.
5. Não mude de rede, de equipamento ou de infraestrutura durante a série.
6. Anote o `event_id` e copie o registro `[LATENCIA_FREEFLOW]` correspondente.
7. Guarde os logs do Monitor Serial e da Vercel.

### Inicialização a frio (opcional, em série separada)
Se quiser analisar o primeiro acesso após um período de inatividade da função em nuvem, faça uma passagem separada depois da pausa e identifique-a como teste de inicialização a frio. Não misture esse resultado com a amostra de operação estabilizada; apresente-o separadamente.

## 7. Organizar os dados

Para cada evento, registre pelo menos:

| Campo | Origem |
|---|---|
| Número do teste | Planilha |
| ID do evento | `[LATENCIA_FREEFLOW]` |
| Faixa | `[LATENCIA_FREEFLOW]` |
| Captura até resposta HTTP (ms) | Monitor Serial |
| POST HTTP (ms) | Monitor Serial |
| Criação/persistência inicial (ms) | Log `LATENCIA_DB_CRIAR_EVENTO` |
| Análise total (ms) | Log `Tempo total da análise` |
| Inferência IA (ms) | Log `Tempo da IA`; pode ser 0 quando o modelo não é acionado |
| Finalização da cobrança (ms) | Log `LATENCIA_EVENTO` |
| Backend até resposta (ms) | Log `LATENCIA_EVENTO` e `LATENCIA_HTTP` |
| Captura até recebimento (ms) | `[LATENCIA_FREEFLOW]` |
| Recebimento até processamento (ms) | `[LATENCIA_FREEFLOW]` |
| Consulta dashboard (ms) | `[LATENCIA_FREEFLOW]` |
| Renderização (ms) | `[LATENCIA_FREEFLOW]` |
| Captura até exibição (ms) | `[LATENCIA_FREEFLOW]` |

Use `event_id` para relacionar os registros da mesma passagem. Nem todas as etapas são estritamente sequenciais: por isso, **não some os tempos parciais para obter a latência total**. Use diretamente `captura_ate_exibicao_ms` como medida ponta a ponta observada no navegador.

## 8. Calcular as estatísticas

Com 50 valores de `captura_ate_exibicao_ms`, calcule:

- Média: `=MÉDIA(intervalo)`
- Desvio-padrão amostral: `=DESVPAD.A(intervalo)`
- Mínimo: `=MÍNIMO(intervalo)`
- Máximo: `=MÁXIMO(intervalo)`
- P95: `=PERCENTIL.INC(intervalo;0,95)`

Repita os cálculos para as outras colunas de tempo quando houver amostras suficientes. Apresente a latência total separadamente dos tempos internos.

## 9. Verificações de qualidade

- Se `captura_ate_exibicao_ms` for negativo, verifique a sincronização dos relógios e não use o registro até entender a diferença.
- Se `recebimento_ate_processamento_ms` for negativo, confira os timestamps do backend e descarte ou investigue o registro.
- Se não aparecer `[LATENCIA_FREEFLOW]`, confirme que a página já havia terminado a primeira carga, que o evento está entre os últimos 20 exibidos e que o dashboard está atualizando.
- Se o ESP32 não apresentar `HTTP: 200`, identifique a falha antes de considerar a passagem válida.
- Se a página estiver filtrada, remova os filtros para facilitar a identificação dos novos eventos.
- Mantenha registros de falhas e repetições fora da amostra principal, mas documente quantas ocorreram e por quê.

## 10. Interpretação e limitações

A latência captura→exibição inclui o ciclo de atualização automática do dashboard, configurado atualmente para um segundo. Esse intervalo é parte da experiência do operador e deve permanecer incluído na medida ponta a ponta.

Os tempos obtidos pelo ESP32 e pelo navegador usam relógios diferentes; por isso, a medição ponta a ponta depende de sincronização NTP do ESP32 e do relógio do notebook. Os tempos internos medidos com `perf_counter` são durações monotônicas dentro do backend e não dependem da sincronização entre máquinas.

O tempo de inferência da IA só existe quando o modelo é executado. Em eventos fora da janela temporal, o valor será zero ou a análise não será aplicada; registre essa condição e não trate zero como uma inferência instantânea.

A chamada HTTP observada pelo ESP32 inclui rede, conexão TLS, infraestrutura de nuvem, processamento remoto e retorno. Não a descreva como latência pura da rede. O tempo da função Vercel também não mede isoladamente o tempo do banco; as rotinas de persistência e análise são durações de operações que podem incluir consultas, commits e lógica adicional.

Na monografia, diferencie sempre valores medidos, estimativas e limitações. Não apresente resultados antes da execução do experimento físico.
