from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db import transaction


from payments.models import PaymentReconciliation, Payment


class PaymentReconciliationAdminForm(forms.ModelForm):
    class Meta:
        model = PaymentReconciliation
        fields = "__all__"

    confirm_no_checkout = forms.BooleanField(
        required=False,
        label="I confirm that no checkout was created in Asaas"
    )

    def clean(self):
        cleaned_data = super().clean()

        status = cleaned_data.get("status")
        reason = cleaned_data.get("reason")
        resolution_notes = cleaned_data.get("resolution_notes")
        confirm_no_checkout = cleaned_data.get("confirm_no_checkout")

        if status == PaymentReconciliation.Status.RESOLVED:
            if not resolution_notes or not resolution_notes.strip():
                raise ValidationError(
                    "Resolution notes are required when resolving a reconciliation."
                )

        if (
            status == PaymentReconciliation.Status.RESOLVED
            and reason == PaymentReconciliation.Reason.UNKNOWN_CHECKOUT
            and not confirm_no_checkout
        ):
            raise ValidationError(
                'You must confirm that no checkout was created in Asaas'
            )

        return cleaned_data


@admin.register(PaymentReconciliation)
class PaymentReconciliationAdmin(admin.ModelAdmin):
    form = PaymentReconciliationAdminForm

    list_display = (
        "id",
        "payment",
        "reason",
        "status",
        "created_at",
        "resolved_at",
    )

    list_filter = (
        "status",
        "reason",
        "created_at",
    )

    search_fields = (
        "payment__id",
        "payment__provider_payment_id",
        "description",
    )

    readonly_fields = (
        "payment",
        "reason",
        "description",
        "created_at",
        "resolved_at",
    )

    fieldsets = (
        ("Occurrence", {
            "fields": (
                "payment",
                "reason",
                "status",
                "description",
                "created_at",
            )
        }),
        ("Resolution", {
            "fields": (
                "resolution_notes",
                "resolved_at",
            )
        }),
    )

    def save_model(self, request, obj, form, change):
        if obj.status == PaymentReconciliation.Status.RESOLVED:
            if not obj.resolved_at:
                obj.resolved_at = timezone.now()

            reason = getattr(obj, "reason", None)
            cleaned_data = getattr(form, "cleaned_data", {}) or {}

            if (
                    reason == PaymentReconciliation.Reason.UNKNOWN_CHECKOUT
                    and cleaned_data.get("confirm_no_checkout")
            ):
                with transaction.atomic():
                    payment = Payment.objects.select_for_update().get(
                        pk=obj.payment_id
                    )

                    if (
                            payment.status == Payment.Status.PENDING
                            and payment.checkout_status == Payment.CheckoutStatus.UNKNOWN
                    ):
                        payment.checkout_status = Payment.CheckoutStatus.FAILED
                        payment.checkout_locked_until = None

                        payment.save(update_fields=[
                            "checkout_status",
                            "checkout_locked_until",
                            "updated_at",
                        ])

                    super().save_model(request, obj, form, change)
                    return

        else:
            obj.resolved_at = None

        super().save_model(request, obj, form, change)