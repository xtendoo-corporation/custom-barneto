=============================
Barneto POS Customer Deposit
=============================

Entregas a cuenta desde el TPV de Barneto Modas.

En tienda el cliente adelanta dinero (por ejemplo, 300 € de un traje para una
boda) sin que se le entregue ticket, pedido ni anticipo. Este módulo permite
recoger ese dinero desde el TPV para que entre en la caja del día y quede como
saldo a favor del cliente hasta que se le haga el ticket o la factura.

.. contents::
   :local:

Uso en tienda
=============

Registrar una entrega a cuenta
------------------------------

1. En el TPV, abre el menú (☰) y pulsa **Entrega a cuenta**. También está en
   **Acciones**.
2. Si el ticket actual tiene cliente, se usa ese cliente. Si no, se elige en la
   lista de clientes (el ticket no se modifica).
3. Elige la forma de pago (**Efectivo** o **Tarjeta**) y escribe el importe. La
   ventana muestra el saldo a favor que ya tenía el cliente.
4. Pulsa **Registrar entrega**. Aparece un aviso con el nuevo saldo a favor.

No se imprime ticket de venta.

Usar el saldo a favor
---------------------

1. Haz el ticket normal con el cliente puesto.
2. En la pantalla de pago pulsa **Saldo a favor**. Se aplica automáticamente el
   saldo disponible, hasta el total del ticket, y aparece un aviso con el saldo
   del cliente.
3. Cobra el resto con Efectivo o Tarjeta y valida.

El ticket se factura siempre y la factura queda pagada con las entregas a cuenta.
No se puede combinar **Saldo a favor** con **Pendiente de pago** en el mismo
ticket, ni usar más saldo del que tiene el cliente.

Cierre de caja
--------------

Las entregas cuentan en el importe de su forma de pago (efectivo esperado,
tarjeta). Además, el cierre muestra una sección **Entregas a cuenta** con el
detalle por cliente y forma de pago.

Facturas desde el backend
-------------------------

El saldo a favor también aparece como *crédito pendiente* en cualquier factura
del cliente creada desde Ventas o Contabilidad (por ejemplo, la factura de un
encargo hecho con pedido de venta). Se aplica con **Añadir**.

Funcionamiento contable
=======================

* La entrega crea en la sesión un pedido de TPV sin líneas
  (``barneto_is_customer_deposit``) con un único pago, y un asiento en el diario
  del TPV: debe en la cuenta puente del TPV y haber en la cuenta de clientes
  (430) del cliente.
* Al cerrar la sesión, el cobro se cuadra igual que el cobro de una factura:
  efectivo o banco contra la cuenta puente del TPV, que queda conciliada. El
  resultado neto es *Caja/Banco a Clientes*, y el cliente queda con saldo
  acreedor.
* El pedido de la entrega no genera ventas ni impuestos.
* La forma de pago **Saldo a favor** es de tipo *cuenta de cliente* con
  *Identificar cliente* y la marca *Usar entregas a cuenta*. El ticket se
  factura y la factura se concilia con las entregas abiertas del cliente, de la
  más antigua a la más reciente.

Configuración
=============

1. Al instalar se crea la forma de pago **Saldo a favor**. Añádela a la
   configuración del TPV (Punto de venta > Configuración > Ajustes > Formas de
   pago).
2. No requiere más ajustes. Depende de ``barneto_pos_invoice``, que obliga a
   facturar los tickets con cuenta de cliente.

Limitaciones
============

* La devolución de una entrega a cuenta al cliente no se hace desde el TPV: se
  registra como pago al cliente desde Contabilidad.
* Las entregas no repercuten IVA: quedan como saldo a favor en la cuenta del
  cliente y el IVA se devenga en el ticket o la factura final. Si la gestoría
  exige factura de anticipo con IVA en el momento del cobro, habría que
  ampliar el módulo.
* El saldo a favor se consulta en el servidor: con el TPV sin conexión no se
  pueden registrar ni usar entregas.
