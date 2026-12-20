=================================
Barneto Mail IMAP Sent Copy
=================================

Guarda en la carpeta de enviados del buzón (por IMAP ``APPEND``) una copia
exacta de los correos que Odoo envía a clientes y proveedores.

El servidor SMTP de Visualtec no guarda copia de lo que envía Odoo, así que esos
correos no aparecen en la carpeta Enviados de ``info@barnetomodas.com``. Este
módulo añade esa copia sin tocar el envío SMTP.

.. contents::
   :local:

Funcionamiento
==============

1. Odoo envía el correo por SMTP de la forma habitual.
2. Si el envío es correcto y el correo cumple las reglas de filtrado, el mensaje
   MIME final (cabeceras, cuerpo, adjuntos y ``Message-ID``) se guarda en bruto
   en la cola ``mail.imap.sent.queue``. No se abre ninguna conexión IMAP en ese
   momento.
3. El cron *Mail: IMAP Sent Copy Queue* se ejecuta cada 5 minutos. Abre una sola
   conexión IMAP por servidor y lote, busca cada mensaje en la carpeta por
   ``HEADER Message-ID`` y, si no existe, lo añade con el flag ``\Seen`` y la
   fecha de envío.
4. Si el IMAP falla, se registra el error en el log y en la línea de la cola, y
   se reintenta en la siguiente ejecución. Tras 5 intentos la línea queda en
   estado *Error*.
5. El cron *Mail: IMAP Sent Copy Queue Cleanup* borra cada día las líneas en
   estado *Done* con más de 30 días.

Punto de enganche
=================

Se usan dos sobrescrituras pequeñas, las dos con ``super()``:

* ``mail.mail._prepare_outgoing_list()`` añade a cada correo saliente dos
  cabeceras privadas con el id del ``mail.mail`` y el del ``ir.mail_server``
  ya resuelto por ``mail.mail.send()``. Solo se añaden si hay algún servidor con
  la copia IMAP activada.
* ``ir.mail_server.send_email()`` quita esas cabeceras **antes** de llamar a
  ``super()``, así que nunca salen por SMTP ni llegan a la copia. Cuando
  ``super()`` vuelve sin error (envío correcto), encola el ``EmailMessage``.

Por qué así:

* ``send_email()`` es el único punto que tiene el ``EmailMessage`` final, tal
  como se ha enviado: ``From`` ya reescrito según el ``from_filter``, sin la
  cabecera ``Bcc``, con los adjuntos y el ``Message-ID``. Además solo vuelve si
  el SMTP ha aceptado el mensaje.
* ``send_email()`` no recibe el ``mail.mail`` de origen, y el ``Message-ID`` no
  basta para encontrarlo: todos los ``mail.mail`` de un mismo ``mail.message``
  comparten ``Message-ID`` (``mail.mail`` hereda de ``mail.message`` con
  ``_inherits``). Por ejemplo, la notificación a los seguidores internos y el
  correo al cliente de una misma factura tienen el mismo. La cabecera privada
  que se añade en ``_prepare_outgoing_list()`` (que se ejecuta por cada
  ``mail.mail``) identifica el registro exacto.
* Con ``mail.mail._send()`` se tiene el ``mail.mail``, pero no el mensaje
  construido. Para tenerlo habría que copiar el bucle de envío del core.
* El servidor resuelto se toma de ``mail.mail.send()``, que ya aplica el
  ``from_filter`` cuando el correo no tiene servidor asignado.

El encolado se hace dentro de un ``savepoint`` y cualquier excepción se registra
en el log y se descarta: el envío nunca falla por culpa de la copia. La cola
comparte la transacción del envío. Si la transacción se deshace, se deshacen a
la vez el estado del ``mail.mail`` y su línea de la cola.

Qué correos se copian
=====================

Se copian solo los correos que cumplen **todas** estas condiciones:

* Se han enviado por un servidor de correo saliente con *Copy to Sent folder
  (IMAP)* activado.
* El ``From`` final contiene la dirección de *Copy Only From* o, si está vacía,
  el usuario IMAP. No se distinguen mayúsculas.
* El correo va a clientes o proveedores desde un documento (se explica a
  continuación), salvo que *Copy Notifications* esté activado.

Criterio para excluir las notificaciones internas y automáticas, revisado en el
código de ``mail`` 18:

* ``message_type`` debe ser ``comment`` o ``auto_comment``. ``comment`` es lo
  que generan el botón *Enviar mensaje* del chatter y los asistentes de envío
  (presupuestos, pedidos, facturas con ``account.move.send``, compras).
  ``auto_comment`` son los acuses automáticos a clientes, como las plantillas
  de etapa o la confirmación de un pedido. Se excluyen estos tipos:

  * ``notification``: seguimiento de campos y mensajes del sistema.
  * ``user_notification``: asignación de actividades, invitación como
    seguidor, ``message_notify``.
  * ``email_outgoing``: correos enviados directamente con
    ``mail.template.send_mail()``, como el restablecimiento de contraseña, las
    invitaciones de registro y de portal, o los resúmenes (*digest*).

* El subtipo debe existir y no ser interno. Esto excluye las notas internas y
  las actividades.
* El correo debe estar ligado a un documento (``model`` y ``res_id``), y ese
  documento no puede ser un canal de Discuss.
* Al menos un destinatario debe ser externo: un partner que no es usuario
  interno, o una dirección de ``email_to`` que no es de un usuario interno.
  Cuando un mensaje se notifica a la vez al cliente y a los seguidores internos,
  Odoo crea un ``mail.mail`` por grupo. Se copia el del cliente y se descarta el
  de los internos.

Si un mismo ``Message-ID`` sale varias veces (un correo por partner notificado),
se guarda una sola copia: la del primer envío.

Configuración
=============

En *Ajustes > Técnico > Correo > Servidores de correo saliente*, abra el
servidor de Visualtec y rellene la pestaña *Copy to Sent (IMAP)*:

* *Copy to Sent folder (IMAP)*: activado.
* *IMAP Server*: servidor IMAP de Visualtec, normalmente el mismo host que el
  SMTP.
* *IMAP Encryption* y *IMAP Port*: SSL/TLS y 993, o STARTTLS y 143.
* *IMAP Username* y *IMAP Password*: las credenciales del buzón
  ``info@barnetomodas.com``. La contraseña solo la ven los administradores.
* *Sent Folder*: pulse *Test IMAP Connection*. La notificación lista las
  carpetas del buzón y sugiere la que tiene el atributo ``\Sent``. Copie ese
  nombre (por ejemplo ``INBOX.Sent`` o ``Enviados``).
* *Copy Only From*: vacío, para usar el usuario IMAP, o la dirección concreta.
* *Copy Notifications*: desactivado, salvo que el cliente quiera también las
  notificaciones internas.

Los nombres de carpeta pueden tener caracteres no ASCII: se codifican en UTF-7
modificado de IMAP. Se aceptan con delimitador ``.`` o ``/``: si se escribe
``INBOX/Sent`` y el servidor usa ``.``, se resuelve a ``INBOX.Sent``.

Cola
====

*Ajustes > Técnico > Correo > IMAP Sent Copy Queue* (modo desarrollador).
Muestra los correos pendientes, enviados y con error. Tiene filtros por estado y
la acción *Retry*, que reinicia los intentos y lanza el cron.

Limitaciones
============

* Solo se copian los correos que pasan por ``mail.mail``. Los que se envían
  llamando directamente a ``ir.mail_server.send_email()`` no se copian.
* El servidor IMAP debe permitir ``SEARCH HEADER Message-ID`` para evitar
  duplicados. Los servidores habituales (Dovecot, Courier) lo permiten.
* El mensaje en bruto ocupa espacio en el filestore hasta que la limpieza borra
  la línea (30 días después de copiarse).
