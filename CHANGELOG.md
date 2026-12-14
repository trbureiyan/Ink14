# Cambios

## 0.2.0 preliminar (2026-12-14)

Gran mejora visual y correcciones.

### Mejora visual

- Nueva pantalla de inicio: un estado, como mucho una acción destacada y la tinta siempre a la vista.
- Cada situación tiene su titular e icono: al día, toca imprimir, imprimiendo, confirmar la hoja, impresora no encontrada o que requiere atención, pospuesto y error.
- Solo aparecen los botones que aplican en ese momento.
- Tres secciones en lugar de cuatro: Inicio, Historial y Ajustes. Las lecturas de tinta anteriores pasan a Historial.
- Temas claro y oscuro con colores revisados.
- Iconos de Tabler (licencia MIT), sin dependencias nuevas.
- Icono de la aplicación: isotipo cobalto sobre un cuadro color papel, en la ventana y en los accesos directos.
- El historial muestra el intervalo como texto y la evidencia completa al pasar el ratón.

### Correcciones

- La detección reconoce la impresora cuando Windows solo registra su dirección IPPS como `https`.
- La ventana sigue el trabajo en cola y ofrece confirmar la página cuando Windows termina con él; antes podía quedarse en «En cola».

## 0.1.0 preliminar

- Primera versión experimental de la aplicación y documentación pública.
- Mantenimiento con SQLite, ejecución programada y confirmación visual.
- Telemetría local y vista previa del patrón; no se ha validado la salida física.
- Detección de Python 3.13 y comprobación de instalación, actualización y desinstalación en una instancia temporal.
