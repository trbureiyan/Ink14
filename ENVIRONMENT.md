# Entorno de referencia

Se inspeccionó una HP Smart Tank 583 con Windows 11 Pro 24H2 y el controlador Microsoft IPP Class Driver. El dispositivo anunciaba una cola IPP, con IPPS y EWS accesibles en la red local. Los resultados corresponden a una unidad y no garantizan compatibilidad con otros modelos o configuraciones.

## Capacidades observadas

- IPPS devolvió identidad, estado, soporte de color y lecturas estimadas de los cuatro colores. El dispositivo utilizaba un certificado autofirmado.
- EWS/CDM ofrecía información de estado, consumibles y contadores. SNMP respondió, pero sus filas de cartuchos no permitían calcular niveles fiables por depósito.
- GDI aceptó, sin iniciar una impresión, ajustes de una copia en color para A4 y Carta.
- No se verificó una impresión física ni el despertar efectivo desde suspensión. La conversión del controlador no garantiza el uso de los cuatro canales.

Una impresora inaccesible no puede distinguirse con certeza de una apagada, desconectada o con dirección cambiada. Windows puede aceptar un trabajo sin que este llegue al papel, y la desaparición de la cola no confirma su resultado.

## Referencias

- [HP: Sleep Mode](https://support.hp.com/gb-en/document/ish_11051136-11051180-16)
- [Manual HP Smart Tank 580–590](https://kaas.hpcloud.hp.com/pdf-public/pdf_4228390_en-US-1.pdf)
- [IPP RFC 8011](https://www.rfc-editor.org/rfc/rfc8011)
- [Printer-MIB RFC 3805](https://www.rfc-editor.org/rfc/rfc3805)
