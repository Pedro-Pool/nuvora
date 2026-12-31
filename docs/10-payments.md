# 10 - Pagamentos (`payments`)

## Modelos

### `Payment`

| Campo | Tipo | Notas |
|---|---|---|
| `order` | `ForeignKey(Order)` | `on_delete=PROTECT`, `related_name='payments'` |
| `reference` | `UUIDField` | Único, padrão `uuid4` |
| `provider` | `CharField(20)` | Choices: asaas, manual |
| `status` | `CharField(20)` | Choices: pending, approved, failed, canceled, refunded |
| `checkout_status` | `CharField(20)` | Choices: queued, processing, created, failed, unknown |
| `checkout_attempt_id` | `UUIDField` | ID da locação da tarefa de checkout |
| `checkout_locked_until` | `DateTimeField` | Expiração da locação |
| `amount` | `DecimalField(12, 2)` | Constraint `amount > 0` |
| `currency` | `CharField(3)` | Padrão "BRL" |
| `provider_payment_id` | `CharField(255)` | ID do pagamento na Asaas |
| `provider_checkout_id` | `CharField(100)` | ID do checkout na Asaas |
| `provider_checkout_url` | `URLField(500)` | Link do checkout Asaas |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

### `AsaasWebhookEvent`

| Campo | Tipo | Notas |
|---|---|---|
| `event_id` | `CharField(255)` | Único |
| `event_type` | `CharField(100)` | Tipo do evento |
| `processed` | `BooleanField` | Padrão `False` |
| `received_at` | `DateTimeField` | `auto_now_add` |
| `processed_at` | `DateTimeField` | Nulo |
| `payment` | `ForeignKey(Payment)` | `on_delete=PROTECT`, nulo |

### `PaymentOutbox`

| Campo | Tipo | Notas |
|---|---|---|
| `payment` | `ForeignKey(Payment)` | `related_name='outbox_events'` |
| `status` | `CharField(20)` | Choices: pending, processing, published |
| `reservation_id` | `UUIDField` | ID da locação do dispatcher |
| `attempts` | `PositiveIntegerField` | Padrão 0 |
| `available_at` | `DateTimeField` | Quando pode ser processado |
| `created_at` / `published_at` | `DateTimeField` | `auto_now_add` / nulo |
| `last_error` | `TextField` | Último erro de tentativa |

Índice: `(status, available_at)`. Constraint: um evento de outbox por pagamento.

### `PaymentReconciliation`

| Campo | Tipo | Notas |
|---|---|---|
| `payment` | `ForeignKey(Payment)` | `related_name='reconciliations'` |
| `reason` | `CharField(30)` | Choices: late_payment, unknown_checkout |
| `status` | `CharField(20)` | Choices: pending, resolved |
| `description` / `resolution_notes` | `TextField` | Em branco |
| `created_at` / `resolved_at` | `DateTimeField` | `auto_now_add` / nulo |

## Endpoints

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `GET` | `/api/payments/` | Lista pagamentos dos pedidos do usuário | Autenticado (throttled) |
| `POST` | `/api/payments/` | Cria pagamento e enfileira checkout Asaas | Autenticado (throttled) |
| `GET` | `/api/payments/{payment_id}/` | Detalhe de um pagamento | Autenticado |
| `GET` | `/api/payments/checkout/success/` | Retorno do checkout (sucesso) | Público |
| `GET` | `/api/payments/checkout/cancel/` | Retorno do checkout (cancelado) | Público |
| `GET` | `/api/payments/checkout/expired/` | Retorno do checkout (expirado) | Público |
| `POST` | `/api/payments/webhook/asaas/` | Webhook da Asaas | Público (token verify) |

## Criação de pagamento (`POST /api/payments/`)

1. Valida que a ordem existe e pertence ao usuário.
2. A ordem deve estar em `pending` ou `confirmed`.
3. Se já existe um pagamento `approved` para a ordem, retorna `400`.
4. Se existe um pagamento `pending` com `checkout_status` diferente de `failed`, retorna `409`.
5. Se o pagamento `pending` tem `checkout_status == failed` e não há reconciliação pendente, é
   reaberto: o evento de outbox é reposicionado como `pending` e disponível imediatamente.
6. Caso contrário, cria um novo `Payment` (status `pending`, provider `asaas`) e um
   `PaymentOutbox` (`pending`, `available_at = now`).
7. Retorna `202 Accepted` — o checkout será criado de forma assíncrona pelo Celery.

Rate limiting: 20 requisições por minuto (throttle scoped `payment_create`).

## Fila de saída (outbox) e checkout Asaas

O Celery beat executa `dispatch_checkout_outbox` a cada 30 segundos:

1. Seleciona até 50 eventos de outbox com `status` em `pending`/`processing` e
   `available_at <= now`, usando `select_for_update(skip_locked)` (locação de 2 minutos, múltiplas
   instâncias não processam o mesmo evento).
2. Para cada evento, enfileira a tarefa `create_asaas_checkout_task` e marca o evento como
   `published`.

A tarefa `create_asaas_checkout_task`:

1. Bloqueia o pagamento por ID e verifica se a tarefa ainda é dona da locação (`attempt_id`,
   `checkout_status`, `status == pending`).
2. Define `checkout_status = processing`, `checkout_attempt_id` e `checkout_locked_until` (2
   minutos).
3. Chama `create_asaas_checkout(payment)`, que monta o payload (itens do pedido, URLs de
   sucesso/cancelamento/expiração, externalReference = UUID do pagamento) e faz `POST` para a
   Asaas (`/checkouts`).
4. Valida a resposta: `checkout_id` e `checkout_link` devem ser strings válidas; o link deve ser
   `https` no host configurado (`ASAAS_CHECKOUT_HOST`).
5. Em sucesso: salva `provider_checkout_id`, `provider_checkout_url`,
   `checkout_status = created`; resolve reconciliações `unknown_checkout` pendentes.
6. Em `AsaasUnknownResultError` (incerteza): marca checkout como `unknown` e cria reconciliação
   `unknown_checkout` pendente para revisão manual.
7. Em `AsaasRequestRejectedError` (rejeição direta 4xx): marca checkout como `failed`.

Tratamento de erros HTTP da Asaas:
- `408/409/429` → resultado incerto (checkout pode ter sido criado) → `unknown` + reconciliação.
- `4xx` outros → rejeição direta → `failed`.
- Erros de rede → `unknown` + reconciliação.

## Webhooks da Asaas (`POST /api/payments/webhook/asaas/`)

O endpoint é `csrf_exempt` e sem autenticação DRF, mas exige o cabeçalho
`asaas-access-token` igual a `ASAAS_WEBHOOK_TOKEN` (verificação com
`secrets.compare_digest` — fail-closed).

Fluxo do webhook:

1. Valida o token; retorna `401` se ausente/desconforme.
2. Valida o corpo JSON (deve ser um objeto com `id`, `event`, `checkout`).
3. Ignora eventos que não sejam `CHECKOUT_CREATED` ou `CHECKOUT_PAID` (retorna `200`).
4. Valida `externalReference` como UUID e confere que corresponde ao pagamento.
5. Valida que o status do checkout na Asaas corresponde ao tipo do evento
   (`CHECKOUT_CREATED` → `ACTIVE`, `CHECKOUT_PAID` → `PAID`).
6. **Idempotência**: se o `event_id` já foi processado para o mesmo pagamento, retorna `200`.

### `CHECKOUT_CREATED`

- Busca o pagamento pelo `externalReference` (UUID do pagamento).
- Valida o link de checkout: esquema `https`, hostname igual a `ASAAS_CHECKOUT_HOST`, sem
  usuário/senha na URL.
- Salva `provider_checkout_id`, `provider_checkout_url`, define
  `checkout_status = created` e limpa o lock.
- Resolve reconciliações `unknown_checkout` pendentes.

### `CHECKOUT_PAID`

- Busca o pagamento pelo `provider_checkout_id`.
- Chama a Asaas (`GET /payments?checkoutSession=<id>`) para verificar o pagamento.
- Confere: `checkoutSession` corresponde, valor é válido e positivo, status é `CONFIRMED`, valor
  corresponde ao `amount` do pagamento.
- Confere que os itens do checkout (nome, valor, quantidade) correspondem exatamente aos itens do
  pedido.
- Se o pagamento/local já estiver em estado terminal, cria reconciliação `late_payment` pendente.
- Caso contrário: marca pagamento como `approved` e pedido como `confirmed` (se ainda `pending`).

## Reconciliação

Quando o webhook não pode confirmar o status local (pagamento já terminal ou checkout com resultado
inescerto), é criada uma `PaymentReconciliation` com status `pending`:

- `late_payment`: a Asaas confirmou o pagamento, mas o pagamento/pedido local já estavam em
  estado terminal.
- `unknown_checkout`: o resultado da criação do checkout na Asaas é incerto.

No admin Django, `PaymentReconciliationAdmin` exige `resolution_notes` ao resolver e, para
motivo `unknown_checkout`, uma confirmação de que nenhum checkout foi criado na Asaas antes de
marcar o checkout local como `failed`.

## Admin

O admin registra `PaymentReconciliation` com formulário personalizado (`confirm_no_checkout`),
filtros por `status` e `reason`, e busca por pagamento. `Order` e `Review` também estão registrados.
