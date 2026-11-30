# Distributed Slides

**Distributed Slides** es un editor web de presentaciones colaborativas desarrollado para el proyecto de CMP5001. Permite crear *decks* privados, añadir y configurar *slides* con texto y figuras, publicar un *deck* y compartirlo con otras cuentas para editarlo. La demostración muestra a dos personas trabajando en paralelo sobre un clúster de tres réplicas.

El estado compartido se replica mediante *Raft*. El *leader* ordena las operaciones, y una escritura se confirma cuando la mayoría la incorpora al *log* y la aplica. Cada elemento compartido usa un *lock* exclusivo, un *fencing token* y una versión para impedir que una sesión anterior o una edición desactualizada sobrescriba cambios confirmados. Los *locks* se renuevan mientras el elemento está seleccionado y pueden expirar mediante una operación confirmada por *Raft*.

## Qué incluye la aplicación

- **Edición y publicación.** Cada cuenta puede crear *drafts* locales, editar sus *slides* sin solicitar *locks* y publicar una copia completa en el clúster. Publicar no concede acceso a otras cuentas.
- **Colaboración y permisos.** El propietario puede otorgar acceso `VIEW` o `EDIT` a otra cuenta y revocarlo. La lista de *decks* muestra los propios y los compartidos según el permiso vigente.
- **Sincronización y recuperación.** Las lecturas de contenido compartido pasan por el *leader* y una barrera *ReadIndex*. El cliente conserva las ediciones pendientes en un *journal* durable, reintenta solicitudes con el mismo identificador y permite revisar cambios que entraron en conflicto o quedaron retenidos tras una revocación.
- **Interfaz de demostración.** La *UI* de Svelte presenta dos puestos, uno por cuenta, el editor, el estado de las réplicas y controles de fallas. Un *gateway* local sirve la *UI* y la *API*, mantiene los *bearer tokens* fuera del navegador y comunica los cambios mediante *Server-Sent Events*.
- **Pruebas de fallas.** El proyecto incluye escenarios para caída del *leader*, particiones, recuperación de réplicas y comportamiento de los *locks*, además de un *checker* para los historiales generados.

## Requisitos

- Python 3.11 o posterior y `pip` para ejecutar el clúster en modo local.
- Node.js 24 y `npm` para instalar y compilar la *UI*.

## Levantar la aplicación

Ejecuta estos comandos desde la raíz del repositorio. Usa una terminal para el clúster y otra para el *gateway*.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cd ui
npm ci
npm run build
cd ..
STAGE_F_ALL_VOTERS_READY=1 .venv/bin/python cluster.py up --local
.venv/bin/python cluster.py status
```

En la segunda terminal, desde la raíz del repositorio:

```sh
.venv/bin/python ui_gateway.py --chaos
```

Abre [http://127.0.0.1:8080](http://127.0.0.1:8080). La *UI* ofrece las cuentas de demostración Santiago y Sofía. Cada una debe iniciar sesión en un puesto distinto. Crea un *draft*, publícalo y usa el panel de acceso para compartirlo. La guía [docs/ui-demo.md](docs/ui-demo.md) describe el recorrido completo y las fallas que pueden provocarse desde la interfaz.

La variable `STAGE_F_ALL_VOTERS_READY=1` indica que las tres réplicas ejecutan la versión compatible con el esquema de presentaciones actual. En un clúster nuevo, permite que el *leader* confirme su activación antes de publicar *decks*. La opción `--chaos` habilita los controles de fallas de la *UI*. Si se omite, la aplicación funciona con esos controles deshabilitados.

Para desarrollar la *UI*, deja el *gateway* activo y ejecuta `npm run dev` dentro de `ui/`. El servidor de Vite redirige las solicitudes `/api` al *gateway* en el puerto 8080. La compilación de producción se sirve desde `ui/dist`.

Cuando termines, detén el *gateway* con `Ctrl+C` y apaga el clúster:

```sh
.venv/bin/python cluster.py down
```

`cluster.py down` y un nuevo `cluster.py up` eliminan `run/` después de archivar los historiales y los *logs* de roles disponibles en `historiales/`. El estado local de los puestos y sus *journals* se conserva aparte en `ui-state/`. Si vas a iniciar una demostración con un catálogo de cuentas distinto al activado previamente, comienza con un clúster limpio, como indica [docs/ui-demo.md](docs/ui-demo.md).

## Componentes principales

| Componente | Responsabilidad |
| --- | --- |
| `app.py`, `raft_core.py`, `state_machine.py` | Integración con el *runtime* del curso, consenso *Raft* y aplicación del estado replicado. |
| `authenticated_client.py`, `client_journal.py` | Autenticación, reintentos, *journal* durable y recuperación de ediciones. |
| `ui_gateway.py` | *Gateway* local entre la *UI* y las réplicas, con sesiones y credenciales por puesto. |
| `ui/` | *UI* de Svelte para edición, acceso compartido y observación del clúster. |
| `cluster.py`, `chaos.py`, `scenarios/`, `check.py` | Inicio del clúster, inyección de fallas, escenarios y verificación de historiales. |

El *gateway* y la *UI* son una demostración local para dos puestos. Las decisiones de diseño y el alcance de las garantías están documentados en [GLOSSARY.md](GLOSSARY.md), [docs/adrs/](docs/adrs/) y [docs/ui-demo.md](docs/ui-demo.md).
