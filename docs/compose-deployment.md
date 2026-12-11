# Despliegues Compose desde manifiestos

`/.github/workflows/deploy-compose.yml` es el workflow reusable para desplegar en VMs existentes. Prepara Docker por SSH con `scripts/prepare_compose_host.sh`, instala la configuración de backup que declara cada servicio, ejecuta el backup `pre-deploy` cuando existe un volumen previo y despliega los Compose seleccionados. No crea VMs ni recursos de un proveedor cloud.

## Purpleblue central

`purpleblue-deploy` conserva un workflow llamador que usa [`deploy-purpleblue-central.yml`](../.github/workflows/deploy-purpleblue-central.yml). Ese reusable obtiene `compose.yml`, `gateway.yml` y `backup.yml` del repositorio llamador y ejecuta aquí los scripts de preparación y despliegue. Solo acepta llamadas de `steven-mendoza-z/purpleblue-deploy`. Las variables se leen del Environment `PurpleblueProduction`; el workflow llamador reenvía los secretos de repositorio requeridos.

## Consumir el workflow

El repositorio consumidor conserva un YAML en su raíz y llama el reusable workflow con:

```yaml
jobs:
  deploy:
    uses: steven-mendoza-z/purpleblue-infra/.github/workflows/deploy-compose.yml@<infra-commit-sha>
    with:
      manifest_path: purpleblue-deploy.yml
      deployment_id: purpleblue-central
      refresh: false
      rebuild: false
    secrets:
      infra_read_token: ${{ secrets.INFRA_REPOSITORY_TOKEN }} # solo si purpleblue-infra es privado
      deploy_ssh_private_key: ${{ secrets.DEPLOY_SSH_PRIVATE_KEY }}
      postgres_password: ${{ secrets.POSTGRES_PASSWORD }}
      django_secret_key: ${{ secrets.DJANGO_SECRET_KEY }}
      iam_jwt_private_key: ${{ secrets.IAM_JWT_PRIVATE_KEY }}
      iam_oauth_encryption_key: ${{ secrets.IAM_OAUTH_ENCRYPTION_KEY }}
      email_host_password: ${{ secrets.EMAIL_HOST_PASSWORD }}
      iam_google_client_secret: ${{ secrets.IAM_GOOGLE_CLIENT_SECRET }}
      iam_gateway_event_secret: ${{ secrets.IAM_GATEWAY_EVENT_SECRET }}
      iam_repository_token: ${{ secrets.IAM_REPOSITORY_TOKEN }}
      gateway_repository_token: ${{ secrets.GATEWAY_REPOSITORY_TOKEN }}
      nginx_repository_token: ${{ secrets.NGINX_REPOSITORY_TOKEN }}
      backup_alert_webhook_url: ${{ secrets.BACKUP_ALERT_WEBHOOK_URL }}
```

El repositorio necesita acceso de Actions al workflow reusable si es privado. El workflow vuelve a consultar el manifiesto del repositorio llamador en la misma revisión que GitHub ejecutó. La validación comprueba el esquema, los servicios, las rutas, las fuentes, los deployments y la topología declarados en ese manifiesto; no hay una allowlist central de repositorios o servicios. Controla quién puede ejecutar Actions y protege los GitHub Environments del consumidor, porque el manifiesto elige qué Environment usa cada deployment.

Para desplegar otro ambiente de un manifiesto que declare varios deployments, pasa su `deployment_id`. En topología 2, cada ejecución procesa uno de los dos deployments aislados. Topología 3 procesa el deployment integrado. Los dos ambientes de topología 2 deben tener IDs de deployment y GitHub Environments separados.

## Valores protegidos

Configura estos valores en el GitHub Environment que autoriza el deployment. El manifiesto solo menciona nombres de variables y secretos; los valores se resuelven en Actions.

Las versiones fijadas de Docker Engine, Docker CLI, containerd y Compose están en `scripts/prepare_compose_host.sh`, separadas por codename Ubuntu (`jammy`, `noble` y `stonking`). La preparación quita primero los paquetes Docker de Ubuntu que entran en conflicto con Docker CE. Para cambiar una versión, actualiza esos pins en una revisión de `purpleblue-infra`; no hace falta crear una variable de Environment.

| Tipo | Nombre | Contenido |
| --- | --- | --- |
| Variable | `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_PORT` | VM existente y cuenta de despliegue con sudo sin contraseña. |
| Variable | `DEPLOY_SSH_KNOWN_HOSTS`, `DEPLOY_SSH_FINGERPRINT` | Clave de host fijada y su fingerprint SHA256. |
| Variables de runtime | Variables individuales de GitHub | Cada referencia `runtime.variables.*.var` del manifiesto se resuelve directamente contra las variables del repositorio/Environment. No se necesita un JSON contenedor. |
| Secret | `DEPLOY_SSH_PRIVATE_KEY` | Clave SSH privada para la cuenta indicada por `DEPLOY_USER`. Se acepta PEM/OpenSSH o Base64 del texto de la clave. |
| Secret opcional | `INFRA_REPOSITORY_TOKEN` | Token con `contents: read` para consultar este repositorio si es privado. En repositorios públicos se usa el `GITHUB_TOKEN` automáticamente. |
| Secretos runtime | Secretos individuales de GitHub | Las claves listadas en `runtime.secrets` y `runtime.secret_files` se pasan por nombre. Cuando el manifiesto declara `runtime.managed_redis`, Compose levanta Redis con AOF en un volumen persistente y el servidor genera una contraseña local una sola vez; el workflow incorpora esa URL al JSON runtime sin enviarla a GitHub Actions. |
| Secretos opcionales | `IAM_REPOSITORY_TOKEN`, `GATEWAY_REPOSITORY_TOKEN`, `NGINX_REPOSITORY_TOKEN` | Tokens de solo lectura para clonar los repositorios fuente respectivos si son privados. |
| Secret | `BACKUP_PROFILE_SECRETS` | Credenciales del perfil de backup en líneas `KEY=value`, según el esquema de backup-sys. |
| Secret | `BACKUP_SYS_REPOSITORY_TOKEN` | Token con `contents: read` si el workflow reusable de backup-sys es privado. |
| Secret opcional | `BACKUP_ALERT_WEBHOOK_URL` | Webhook HTTPS para avisos de fallo de los timers de backup-sys. |

Por ejemplo, `runtime.variables.IAM_JWT_ISSUER` con `{var: IAM_JWT_ISSUER}` se obtiene directamente de la variable GitHub `IAM_JWT_ISSUER`. `runtime.secret_files` y `runtime.secrets` se resuelven por nombre desde los secretos GitHub reenviados al workflow. No agregues valores secretos al manifiesto ni a los resúmenes de Actions.

## Versiones y actualización runtime

Cada servicio fija `source.repository`, `source.ref` (SHA completo recomendado) y `version`. El workflow resuelve el ref a SHA y guarda el resultado en `/var/lib/purpleblue-infra/<repo>/<environment>/<service>.json`. Si coinciden la versión y el SHA, omite build y deploy. Un cambio de SHA hace build de servicios `build: true` o pull de servicios de imagen. `refresh: true` vuelve a instalar la configuración actual y reinicia sin rebuild. `rebuild: true` vuelve a construir servicios con fuente aunque el SHA no cambie; en servicios `build: false` no fuerza un pull.

Los archivos `.env` y runtime se transfieren desde el runner con permisos restrictivos. El estado de versión no contiene variables ni secretos. Los backups se configuran primero y el backup previo se exige antes de una actualización cuando el volumen ya existe. En el primer deploy, backup-sys omite el backup previo si su volumen bootstrap aún no existe.

## Topologías

- `1`: un deployment central con servicios Purpleblue seleccionados.
- `2`: dos deployments aislados declarados en un solo manifiesto: una copia Purpleblue y un ambiente de negocio independiente con su Gateway y perfiles de backup.
- `3`: un deployment integrado donde servicios Purpleblue y servicios del consumidor comparten proyecto/red/Gateway.

Cada consumidor declara explícitamente sus servicios y repositorios fuente. Para topologías 2/3, usa proyectos Compose, redes, rutas, rutas de instalación, backups y GitHub Environments independientes según corresponda.
