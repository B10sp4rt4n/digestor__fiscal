"""USD invoice application from a declared MXN deposit, using decimal arithmetic."""
from decimal import Decimal, ROUND_HALF_UP, localcontext
from app.services.fiscal_rules import decimal_value, money

TEN = Decimal('0.0000000001')
SIX = Decimal('0.000001')

def usd_application(received_amount, exchange_rate):
    rate = decimal_value(exchange_rate, positive=True)
    received = Decimal(str(received_amount))
    if received <= 0 or money(received) != received:
        raise ValueError('El depósito debe ser positivo y tener hasta dos decimales')
    with localcontext() as ctx:
        ctx.prec = 50
        applied = money(received / rate)
        if applied <= 0:
            raise ValueError('El depósito no cubre un centavo de USD')
        # Units of the document currency for one unit of the payment currency.
        equivalence = (applied / received).quantize(TEN, rounding=ROUND_HALF_UP)
        if equivalence <= 0 or money(received * equivalence) != applied:
            raise ValueError('La equivalencia no representa este pago con la precisión admitida')
    return {'amount': f'{applied:.2f}', 'received_amount': f'{received:.2f}',
            'payment_currency': 'MXN', 'exchange_rate': f'{rate:.6f}',
            'equivalence_dr': f'{equivalence:.10f}'}

def payment_tax(value, equivalence):
    with localcontext() as ctx:
        ctx.prec = 50
        return (Decimal(str(value)) / Decimal(equivalence)).quantize(SIX, rounding=ROUND_HALF_UP)
