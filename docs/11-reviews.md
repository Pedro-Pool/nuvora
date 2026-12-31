# 11 - Avaliações (`reviews`)

## Modelo

| Campo | Tipo | Notas |
|---|---|---|
| `user` | `ForeignKey(User)` | `related_name='reviews'` |
| `product` | `ForeignKey(Product)` | `related_name='reviews'` |
| `order_item` | `OneToOneField(OrderItem)` | `on_delete=PROTECT`, `related_name='review'` |
| `rating` | `PositiveSmallIntegerField` | Constraint 1–5 |
| `comment` | `TextField` | Opcional |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

Constraints:
- `review_rating_between_1_and_5`: `rating` entre 1 e 5
- `unique_review_per_user_product`: um usuário avalia um produto no máximo uma vez

## Endpoints

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `GET` | `/api/reviews/` | Lista avaliações (filtro opcional por produto) | Qualquer um |
| `POST` | `/api/reviews/` | Cria uma avaliação | Autenticado |
| `GET` | `/api/reviews/{id}/` | Detalhe da avaliação | Qualquer um |
| `PATCH` | `/api/reviews/{id}/` | Atualiza a própria avaliação | Autenticado (dono) |
| `DELETE` | `/api/reviews/{id}/` | Remove a própria avaliação | Autenticado (dono) |

## Regras de negócio

1. O usuário só pode avaliar um `order_item` de um pedido cujo status seja `delivered` e que
   pertença ao próprio usuário.
2. O usuário só pode avaliar cada produto uma vez. A verificação é feita antes de salvar e, em
   seguida, de forma segura contra condições de corrida (`IntegrityError` no `unique_review_per_user_product`).
3. Ao atualizar uma avaliação existente, o campo `order_item` não pode ser alterado.

## Serialização

- `user`: exibe o `first_name` do usuário (somente leitura).
- `product`: ID do produto (somente leitura).
- `order_item`: chave primária do `OrderItem` (somente gravação, obrigatório na criação).
- `rating`: inteiro entre 1 e 5.
- `comment`: texto livre, opcional.

## Admin

O `ReviewAdmin` exibe `id`, `user`, `product`, `rating`, `created_at`, com filtros por `rating` e
`created_at`, busca por `user__email`, `product__name` e `comment`. Todos os campos são somente
leitura; adição e exclusão estão desabilitadas no admin.
