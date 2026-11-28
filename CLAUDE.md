# INK / 14

Aplicación Windows para mantenimiento de impresoras. La documentación de usuario está en `README.md`.

## Trabajo

- Usa TDD para cambios de comportamiento: prueba fallida, implementación mínima y verificación.
- Mantén los cambios pequeños y respeta los datos y archivos existentes.
- Ejecuta `uv sync --locked`, `uv run --locked python -m pytest -q` y `uv run --locked python -m compileall -q ink14app`.
- Las pruebas automatizadas no demuestran que una página haya salido físicamente.

## Seguridad

- No imprimas ni modifiques impresoras, instalaciones personales o tareas programadas sin autorización explícita.
- Mantén credenciales, direcciones, identificadores, certificados, huellas y diagnósticos reales fuera del repositorio, su historial y los artefactos. Usa datos ficticios en pruebas y ejemplos.
- Mantén planes, notas de ejecución y archivos de skills fuera del repositorio.
- Prueba instalación, actualización y desinstalación en una instancia temporal con `-TestInstance`; `-DryRun` no sustituye esa prueba.
- Conserva el comportamiento de seguridad ante envíos ambiguos: no reintentar automáticamente ni confirmar sin evidencia.

Windows y la HP Smart Tank 583 son la referencia. No prometas compatibilidad general ni portabilidad a Fedora.
