# Accesibilidad

WinZapp está pensado sobre todo para personas ciegas y con baja visión. Esta página dice a qué apuntamos, qué está soportado, qué sabemos que todavía no anda bien y cómo reportar una barrera.

## A qué apuntamos

- Todas las funciones se pueden usar solo con el teclado. La interfaz usa controles estándar de wxPython (listas, cajas de texto, menús, diálogos), no controles dibujados a mano, para que los lectores de pantalla los lean bien.
- Los lectores de pantalla se alcanzan a través de accessible-output2. WinZapp también dice sus propios anuncios (mensajes nuevos, escribiendo, eventos de llamadas, etc.), que se pueden cambiar en Configuración > Accesibilidad.
- Hay sonidos para los eventos (enviar, recibir, grabar, llamadas), así que no dependés solo de la voz.
- La lista de atajos está en el programa (F1) y en la guía de usuario. Muchos atajos se pueden cambiar.

## Lectores de pantalla y sistemas

- Windows 10 y Windows 11, de 64 bits.
- WinZapp funciona con lectores de pantalla en Windows. Fue probado con NVDA por la mayoría de los usuarios.
- No sabemos todavía cómo funciona con otros lectores de pantalla. Los reportes de quienes los usan son bienvenidos.
- El lector de pantalla es opcional.

## Limitaciones conocidas

- Con el motor Neonize, algunas personas reportan que el lector anuncia lento los controles al moverse por un chat con el teclado (#992). Los mensajes se leen normal.
- Las actualizaciones largas del historial pueden congelar la interfaz un rato. Dejar bajo el ajuste "Al abrir un chat, mostrar número de mensajes hasta" lo evita (#812).
- Las funciones que no existen en WhatsApp Web, o que dependen del motor, pueden faltar o funcionar distinto.
- Las versiones alfa pueden tener regresiones de accesibilidad. Si algo que andaba deja de andar después de actualizar, reportalo con el número de versión.

## Cómo reportar una barrera de accesibilidad

Abrí una issue en GitHub: https://github.com/gabrielhhaber/WinZapp_Python/issues

Incluí:

- la versión de WinZapp (Ayuda > Acerca del programa) y el motor (WPPConnect o Neonize);
- tu versión de Windows, tu lector de pantalla y su versión;
- qué hiciste, qué dijo el lector y qué esperabas que dijera;
- para lentitud o congelamientos, la hora aproximada y el registro de Configuración > Avanzadas > "Exportar los registros de esta cuenta...", exportado antes de reiniciar WinZapp. Sacá números de teléfono, nombres y mensajes del registro antes de adjuntarlo.

No hace falta saber programar. Con una descripción simple de lo que pasó alcanza.
