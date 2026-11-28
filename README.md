# <img width="75" height="75" alt="ink14-serigrafia-cobalto" src="https://github.com/user-attachments/assets/9f7b31db-ce0f-47c2-af67-681016a1163f" />

<img width="811" height="423" alt="image" src="https://github.com/user-attachments/assets/e149b757-18bc-420d-b392-a2e05a9df8cc" />

Utilidad ligera para mantenimiento preventivo y monitoreo local de impresoras de tinta. El repositorio se creó inicialmente con el nombre **Printa**. La aplicación se probó localmente con una HP Smart Tank 583; otras impresoras y configuraciones no están verificadas.

> **Estado experimental.** No se ha verificado una impresión física ni la reactivación de la impresora desde suspensión. No sustituye el diagnóstico oficial de HP.

## Funciones

- Ciclos de mantenimiento persistentes, de 14 días inicialmente, y aplazamientos.
- Modo asistido predeterminado; modos automático y manual configurables.
- Patrón de baja cobertura con vista previa y una sola página por intento.
- Lecturas locales de consumibles IPPS, EWS y SNMP cuando estén disponibles.
- Historial en SQLite y comprobaciones mediante el Programador de tareas de Windows.

La aplicación no garantiza impresión exactamente una vez: SQLite y la cola no comparten una transacción. Un envío ambiguo no se reintenta automáticamente y solo la confirmación visual cierra el ciclo. La desaparición de la cola no demuestra que el papel haya salido.

## Requisitos

Windows 11, Python 3.13 y [uv](https://docs.astral.sh/uv/). El entorno de referencia utiliza Windows 11 Pro 24H2 y Python 3.13; otras ediciones y versiones no se han comprobado. La interfaz usa PySide6 Essentials; SQLite es local y se utilizan pywin32 y pysnmp.

El instalador busca una instalación local de Python 3.13 mediante `uv`; también permite especificar el intérprete con `-Python`.

## Instalación y actualización

Desde PowerShell en la carpeta del repositorio:

```powershell
.\install.ps1 -DryRun
.\install.ps1
.\install.ps1 update
```

Si la detección falla, usa `.\install.ps1 -Python "C:\ruta\a\python.exe"`. Usa `-Desktop` para solicitar un acceso directo en el escritorio. El instalador registra una tarea por usuario. La instalación inicia en modo asistido y no imprime. Cierra la aplicación antes de actualizar o desinstalar.

Archivos de la aplicación: `%LOCALAPPDATA%\INK14\app`. Datos, preferencias y registros rotativos: `%LOCALAPPDATA%\INK14\data`. La tarea `INK14-Maintenance` comprueba al iniciar sesión y cada cuatro horas, sin despertar el equipo.

```powershell
.\install.ps1 uninstall
```

La desinstalación conserva los datos. `.\install.ps1 uninstall -RemoveData` los elimina explícitamente.

Para comprobar el instalador sin tocar tu copia habitual, genera un identificador con `$id = [guid]::NewGuid().ToString('N')` y pasa `-TestInstance $id` a cada operación. La instancia usa datos, tarea y accesos directos propios; no permite vincular una impresora.

## Uso y diagnóstico

Abre **INK 14** desde Inicio. La GUI permite consultar el ciclo, ver la vista previa, posponer el mantenimiento y gestionar las preferencias. El siguiente ciclo empieza cuando se confirma visualmente la página.

```powershell
$root = Join-Path $env:LOCALAPPDATA 'INK14\app'
$py = Join-Path $root '.venv\Scripts\python.exe'
$cli = Join-Path $root 'launch.pyw'
& $py $cli status
& $py $cli doctor
& $py $cli discover
& $py $cli print --dry-run
& $py $cli snooze --hours 4
```

`print --yes` autoriza el envío de una página física. `confirm` se debe usar únicamente tras comprobar el código del ciclo en el papel. En modo automático se autoriza el envío cuando el mantenimiento vence; en modo manual no se realizan comprobaciones programadas.

### Vinculación de impresora

`discover` muestra las colas HP Smart Tank y direcciones registradas en Windows. Para usar `enroll` se necesitan la cola, la URI IPPS, el UUID y la huella SHA-256 del certificado del dispositivo:

```powershell
& $py $cli enroll --queue "<cola>" --uri "<uri-ipps>" --identity "urn:uuid:<uuid>" --pin "<sha256>"
```

Obtén y verifica la huella SHA-256 del certificado que presenta el **puerto IPPS de la URI** (normalmente 631), no la de un servicio web distinto. Usa una copia del certificado obtenida por un canal de confianza; si la exportas, calcula la huella sobre su representación DER, no sobre un archivo PEM. No uses una huella tomada de una conexión no verificada como única prueba de identidad. La aplicación comprueba la huella y el UUID; no acepta silenciosamente un certificado nuevo. Al cambiar la cola, se borra la vinculación y hay que volver a configurarla. La detección implementada actualmente está restringida a colas HP Smart Tank.

## Tinta, privacidad y límites

Los porcentajes son **estimaciones proporcionadas por la impresora**; pueden no estar disponibles o estar desactualizados. Una impresora inaccesible no significa tinta agotada. Las lecturas anteriores se conservan identificadas como desactualizadas. No hay sondeo continuo ni servicio de telemetría en la nube; se consulta al abrir la GUI, al solicitarlo o durante el mantenimiento, y opcionalmente en comprobaciones periódicas.

La cola de Windows, el certificado, la configuración y el historial se almacenan localmente. La falta de respuesta no distingue una impresora apagada de un problema de red. El patrón usa colores RGB: el controlador decide la conversión y no se puede garantizar el uso individual de cada tinta.

## Desarrollo y pruebas

```powershell
uv sync --locked
uv run --locked python -m pytest -q
uv run --locked python -m compileall -q ink14app
```

`ink14app/engine.py` contiene la persistencia y el motor; `windows.py`, impresión y cola; `telemetry.py`, consultas locales; `gui.py`, interfaz; `tests/`, pruebas simuladas. Las pruebas automatizadas no confirman una salida física.

Para reportar un problema o proponer cambios, abre un issue o pull request en este repositorio. No adjuntes logs ni datos de red sin revisar su contenido.

## Licencia

El código del proyecto se distribuye bajo [GPL-3.0](LICENSE). Las dependencias tienen licencias propias. El código fuente no incluye los binarios de PySide6 ni Qt: `uv` los obtiene por separado. Antes de redistribuir esos binarios, revisa los avisos y condiciones aplicables a cada componente; consulta [Qt for Python: licencias](https://doc.qt.io/qtforpython-6/commercial/index.html) y los archivos de licencia de los paquetes correspondientes.
