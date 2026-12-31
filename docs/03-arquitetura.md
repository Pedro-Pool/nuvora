# 03 - Arquitetura

## Visão geral

A aplicação é um monorepo Django dividido em apps de domínio. Os clientes se autenticam com JWT e
interagem com lojas, produtos, carrinho, pedidos, pagamentos e avaliações. O processamento
assíncrono de pagamentos roda no Celery com Redis como broker/cache e um banco de dados PostgreSQL
como registro de verdade.

## Apps e responsabilidades

| App | Responsabilidade |
|---|---|
| `users` | Modelo de usuário por e-mail, cadastro, login/refresh/logout (JWT), redefinição de senha |
| `stores` | Uma loja por usuário; produtos pertencem a uma loja ativa |
| `products` | Produtos + categorias; busca pública, ordenação e filtro de faixa de preço |
| `cart` | Carrinho autenticado; adição/atualização/remoção com verificação de estoque e bloqueio de linha |
| `orders` | Criar pedido a partir do carrinho (decremento atômico de estoque), listar/recuperar/cancelar (restauração de estoque) |
| `payments` | Criação de checkout Asaas, ingestão de webhook, fila de saída (outbox), reconciliação |
| `reviews` | Avaliações de produtos; apenas a partir de pedidos entregues, uma por usuário/produto |
| `config` | Configurações, URLs, app Celery, verificação de saúde (`/health/`) |

## Relacionamentos principais dos dados

```
User 1──1 Store
Store 1──N Product
Product 1──N Category (via Category 1──N Product)
User 1──N Order
Order 1──N OrderItem
OrderItem N──1 Product (preço/nome capturados no momento do pedido)
Order 1──N Payment
Payment 1──N AsaasWebhookEvent
Payment 1──1 PaymentOutbox
Payment 1──N PaymentReconciliation
User 1──N Review
Review 1──1 OrderItem
Review 1──1 Product
```

## Fluxos principais

### Criação de pedido (`POST /api/orders/`)
1. Bloqueia o carrinho do usuário e seus itens (`select_for_update`).
2. Bloqueia cada produto; valida estoque; calcula o total.
3. Cria o `Order`, captura `OrderItem`s (nome, preço unitário, quantidade), decrementa estoque,
   limpa o carrinho — tudo em uma única transação.

### Pagamento e checkout Asaas (`POST /api/payments/`)
1. Cria `Payment` (status `pending`) + `PaymentOutbox` (status `pending`, disponível agora).
2. A tarefa do Celery beat `dispatch_checkout_outbox` loca eventos de saída vencidos
   (`select_for_update(skip_locked)`, locação de 2 minutos, máximo 50 por execução) e enfileira
   `create_asaas_checkout_task`.
3. A tarefa de checkout re-bloqueia o pagamento pelo ID da tentativa, chama a Asaas e, em caso de
   sucesso, armazena `provider_checkout_id`/`provider_checkout_url` e define
   `checkout_status = created`.
4. Em caso de incerteza da Asaas (`408/409/429` ou falha de rede) o checkout é marcado como
   `unknown` e é criada uma `PaymentReconciliation` (motivo `unknown_checkout`) para revisão manual.
5. Em rejeição direta (`4xx`) o checkout é marcado como `failed` e pode ser retryado pelo endpoint
   de pagamento.

### Webhooks da Asaas (`POST /api/payments/webhook/asaas/`)
- **Fail-closed**: exige `asaas-access-token` igual a `ASAAS_WEBHOOK_TOKEN` (comparação de tempo
  constante); token ausente/desconforme → `401`.
- **Idempotente**: `AsaasWebhookEvent.event_id` é único; eventos já processados retornam `200`.
- `CHECKOUT_CREATED`: verifica o host/esquema do link de checkout, armazena o ID/URL do checkout do
  provedor e resolve qualquer reconciliação `unknown_checkout` pendente.
- `CHECKOUT_PAID`: verifica o pagamento via Asaas (`GET /payments?checkoutSession=`), confere o
  valor, status `CONFIRMED`, e que os itens do checkout correspondem exatamente aos itens do pedido;
  então marca o pagamento como `approved` e o pedido como `confirmed`. Se o pagamento local já
  estiver em estado terminal, cria uma reconciliação `late_payment` para revisão manual.

### Cancelamento de pedido (`POST /api/orders/{id}/cancel/`)
Permitido para pedidos `pending`/`confirmed` sem pagamento aprovado. Restaura estoque, cancela
pagamentos pendentes e define o pedido como `canceled` — de forma atômica.

### Avaliações (`POST /api/reviews/`)
Exige um `order_item` de um pedido `delivered` pertencente ao usuário; uma avaliação por
usuário/produto (restrição única no banco de dados + tentativa segura contra condições de corrida).

## Concorrência e consistência

- Mutação do carrinho e criação de pedidos usam `select_for_update()` dentro de
  `transaction.atomic()`.
- O dispatcher da outbox loca eventos com `skip_locked` e uma reserva de 2 minutos para que
  múltiplas instâncias de worker/beat nunca processem o mesmo evento duas vezes; as tarefas
  re-verificam a propriedade (ID da tentativa + status) antes de mutar.
- Webhooks são indexados pelo `event_id` da Asaas para idempotência; as transições de
  pagamento/pedido validam os status antes de mutar.
- O estoque é verificado sob bloqueio no momento do pedido; oversells são rejeitados com `400`.

## Modelo de segurança

- **Autenticação**: JWT de acesso (15 min) + refresh (1 dia), rotação habilitada, blacklist após
  rotação.
- **Senhas**: validadores padrão do Django (similaridade, comprimento mínimo, senhas comuns,
  numérico); tokens de redefinição expiram após 1 hora; respostas não revelam se o e-mail existe.
- **Limite de taxa**: login `5/min`, cadastro `10/min`, criação de pedido `30/min`, criação de
  pagamento `20/min`, redefinição de senha `3/hour`, confirmação `5/hour`.
- **Webhooks**: verificação de token com `secrets.compare_digest`; CSRF isento apenas na view do
  webhook.
- **CORS**: `django-cors-headers`, fail-closed — `CORS_ALLOWED_ORIGINS` padrão vazio.
- **Cookies**: `HttpOnly` + `SameSite=Lax`; `Secure` e redirecionamento HTTPS em produção.
- **Cabeçalhos de produção**: HSTS (1 ano, subdomínios),
  `X-Content-Type-Options: nosniff`, política estrita de referrer, `X-Frame-Options`,
  `SECURE_PROXY_SSL_HEADER`.

## Implantação

- WSGI: `gunicorn config.wsgi:application` atrás de um proxy reverso; usuário `app` não-root na
  imagem Docker.
- Execute `manage.py migrate` ao implantar; colete arquivos estáticos se necessário
  (`STATIC_ROOT=staticfiles/` está no `.gitignore`).
- Checklist de produção: `DEBUG=False`, `ENVIRONMENT=production`, `ALLOWED_HOSTS` explícito,
  `SECRET_KEY` e credenciais `ASAAS_*` vindas do ambiente (nunca no código).
