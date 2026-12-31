# 04 - Banco de Dados

## Visão geral

A aplicação usa PostgreSQL como banco de dados de produção (configurado via `DB_*` no `.env`).
Durante os testes locais, pode-se usar SQLite em memória (`config/test_settings.py` era o módulo
temporário usado para isso).

## Modelo por app

### `users.User`

| Campo | Tipo | Notas |
|---|---|---|
| `email` | `EmailField` (unique) | `USERNAME_FIELD` |
| `first_name` | `CharField(150)` | Obrigatório |
| `last_name` | `CharField(150)` | Obrigatório |
| `is_active` | `BooleanField` | Padrão `True` |
| `is_staff` | `BooleanField` | Padrão `False` |
| `created_at` | `DateTimeField` | `auto_now_add` |

### `stores.Store`

| Campo | Tipo | Notas |
|---|---|---|
| `owner` | `OneToOneField(User)` | `related_name='stores'` |
| `name` | `CharField(150)` | Nome da loja |
| `description` | `TextField` | Opcional, em branco permitido |
| `is_active` | `BooleanField` | Padrão `True` |
| `created_at` | `DateTimeField` | `auto_now_add` |

### `products.Category`

| Campo | Tipo | Notas |
|---|---|---|
| `name` | `CharField(100)` | Único |
| `description` | `TextField` | Opcional |
| `created_at` | `DateTimeField` | `auto_now_add` |

### `products.Product`

| Campo | Tipo | Notas |
|---|---|---|
| `store` | `ForeignKey(Store)` | `on_delete=CASCADE`, `related_name='products'` |
| `category` | `ForeignKey(Category)` | `on_delete=PROTECT`, nulo/embranquecido |
| `name` | `CharField(200)` | |
| `description` | `TextField` | Opcional |
| `price` | `DecimalField(10, 2)` | Constraint `price__gt=0` |
| `stock` | `PositiveIntegerField` | Padrão 0 |
| `is_active` | `BooleanField` | Padrão `True` |
| `created_at` | `DateTimeField` | `auto_now_add` |

### `cart.Cart`

| Campo | Tipo | Notas |
|---|---|---|
| `user` | `OneToOneField(User)` | `related_name='cart'` |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

### `cart.CartItem`

| Campo | Tipo | Notas |
|---|---|---|
| `cart` | `ForeignKey(Cart)` | `related_name='items'` |
| `product` | `ForeignKey(Product)` | `on_delete=PROTECT` |
| `quantity` | `PositiveIntegerField` | Padrão 1 |

Constraints:
- `unique_product_per_cart`: `(cart, product)` único
- `cart_item_quantity_gt_zero`: `quantity > 0`

### `orders.Order`

| Campo | Tipo | Notas |
|---|---|---|
| `user` | `ForeignKey(User)` | `related_name='orders'` |
| `status` | `CharField(20)` | Choices: pending, confirmed, processing, shipped, delivered, canceled |
| `total_amount` | `DecimalField(12, 2)` | Constraint `total_amount__gt=0` |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

### `orders.OrderItem`

| Campo | Tipo | Notas |
|---|---|---|
| `order` | `ForeignKey(Order)` | `related_name='items'` |
| `product` | `ForeignKey(Product)` | `on_delete=PROTECT` |
| `product_name` | `CharField(255)` | Nome capturado no pedido |
| `unit_price` | `DecimalField(10, 2)` | Preço capturado no pedido |
| `quantity` | `PositiveIntegerField` | Constraint `quantity > 0` |

Constraint `order_item_unit_price_gte_nonnegative`: `unit_price >= 0`.

### `payments.Payment`

| Campo | Tipo | Notas |
|---|---|---|
| `order` | `ForeignKey(Order)` | `on_delete=PROTECT`, `related_name='payments'` |
| `reference` | `UUIDField` | Único, padrão `uuid4` |
| `provider` | `CharField(20)` | Choices: asaas, manual |
| `status` | `CharField(20)` | Choices: pending, approved, failed, canceled, refunded |
| `checkout_status` | `CharField(20)` | Choices: queued, processing, created, failed, unknown |
| `checkout_attempt_id` | `UUIDField` | Nulo, para locação da tarefa de checkout |
| `checkout_locked_until` | `DateTimeField` | Nulo, expiração da locação |
| `amount` | `DecimalField(12, 2)` | Constraint `amount__gt=0` |
| `currency` | `CharField(3)` | Padrão "BRL" |
| `provider_payment_id` | `CharField(255)` | ID do pagamento na Asaas |
| `provider_checkout_id` | `CharField(100)` | ID do checkout na Asaas |
| `provider_checkout_url` | `URLField(500)` | Link do checkout |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

Constraints:
- `unique_pending_payment_per_order`: um payment `pending` por order
- `unique_asaas_checkout_id`: `provider_checkout_id` único quando provider = asaas e não vazio
- `payment_amount_gt_zero`: `amount > 0`

### `payments.AsaasWebhookEvent`

| Campo | Tipo | Notas |
|---|---|---|
| `event_id` | `CharField(255)` | Único |
| `event_type` | `CharField(100)` | Tipo do evento da Asaas |
| `processed` | `BooleanField` | Padrão `False` |
| `received_at` | `DateTimeField` | `auto_now_add` |
| `processed_at` | `DateTimeField` | Nulo |
| `payment` | `ForeignKey(Payment)` | `on_delete=PROTECT`, nulo |

### `payments.PaymentOutbox`

| Campo | Tipo | Notas |
|---|---|---|
| `payment` | `ForeignKey(Payment)` | `related_name='outbox_events'` |
| `status` | `CharField(20)` | Choices: pending, processing, published |
| `reservation_id` | `UUIDField` | Nulo, ID da locação do dispatcher |
| `attempts` | `PositiveIntegerField` | Padrão 0 |
| `available_at` | `DateTimeField` | Quando o evento pode ser processado |
| `created_at` / `published_at` | `DateTimeField` | `auto_now_add` / nulo |
| `last_error` | `TextField` | Em branco por padrão |

Índice: `(status, available_at)`.
Constraint: `unique_outbox_event_per_payment`.

### `payments.PaymentReconciliation`

| Campo | Tipo | Notas |
|---|---|---|
| `payment` | `ForeignKey(Payment)` | `related_name='reconciliations'` |
| `reason` | `CharField(30)` | Choices: late_payment, unknown_checkout |
| `status` | `CharField(20)` | Choices: pending, resolved |
| `description` | `TextField` | Em branco |
| `resolution_notes` | `TextField` | Em branco |
| `created_at` / `resolved_at` | `DateTimeField` | `auto_now_add` / nulo |

### `reviews.Review`

| Campo | Tipo | Notas |
|---|---|---|
| `user` | `ForeignKey(User)` | `related_name='reviews'` |
| `product` | `ForeignKey(Product)` | `related_name='reviews'` |
| `order_item` | `OneToOneField(OrderItem)` | `on_delete=PROTECT`, `related_name='review'` |
| `rating` | `PositiveSmallIntegerField` | Constraint 1–5 |
| `comment` | `TextField` | Em branco |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

Constraints:
- `review_rating_between_1_and_5`: `rating` entre 1 e 5
- `unique_review_per_user_product`: `(user, product)` único
