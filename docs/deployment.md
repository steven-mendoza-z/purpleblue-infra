# Despliegue central

`.github/workflows/deploy-central.yml` valida `services/catalog.yml`, `environments/central/services.yml` y `environments/central/routes.yml` en cada push a `main`. Después ejecuta el backup previo, llama el workflow reutilizable de IAM y luego el workflow de Gateway. `erp` permanece `planned`, por lo que una selección que lo incluya falla antes de conectarse al servidor.

El workflow reutilizable de IAM se referencia desde este repositorio y recibe el SHA de acción y el SHA de código seleccionados en `environments/central/services.yml`. Habilita el acceso de `purpleblue-infra` a los workflows reutilizables en los ajustes de Actions de `iam-service`, y fija `uses: steven-mendoza-z/iam-service/.github/workflows/deploy.yml@main` a un SHA revisado antes de habilitar despliegues de producción.

## GitHub Environment `PurpleblueProduction`

Configura estas variables de despliegue en el Environment `PurpleblueProduction`:

- `IAM_DEPLOY_PATH`: normalmente `/srv/iam-service`.
- `IAM_CONFIG_DIR`: normalmente `/etc/iam-service` para la instancia central existente.
- `IAM_DEPLOYMENT_CONFIG_JSON`: objeto JSON con las variables de runtime y backup de IAM enumeradas más abajo.
- `DEPLOY_HOST`, `DEPLOY_USER` (`iam-deploy`), `DEPLOY_SSH_PORT`, `DEPLOY_SSH_KNOWN_HOSTS` y `DEPLOY_SSH_FINGERPRINT`.

Guarda estos secretos en el mismo Environment:

- `IAM_REPOSITORY_TOKEN`: token de solo lectura para clonar el repo privado `iam-service`.
- `DEPLOY_SSH_PRIVATE_KEY`.
- `POSTGRES_PASSWORD`, `DJANGO_SECRET_KEY`, `IAM_JWT_PRIVATE_KEY`, `IAM_OAUTH_ENCRYPTION_KEY`, `IAM_GATEWAY_EVENT_SECRET`, `EMAIL_HOST_PASSWORD`, `IAM_GOOGLE_CLIENT_SECRET`.
- `AWS_ACCESS_KEY_ID` y `AWS_SECRET_ACCESS_KEY` para backup-sys/R2.
- `BACKUP_ALERT_WEBHOOK_URL` para notificar fallos de los timers IAM.

Los SHAs de IAM action, IAM source y Gateway se versionan en `environments/central/services.yml` bajo `revisions`. Actualízalos en un PR junto con la selección que debe desplegarse; el workflow valida que sean SHAs completos antes de abrir una conexión al servidor. `iam_source` debe contener el Compose con red backend externa y tag de imagen y el bundle builder. El workflow ejecuta el backup `pre-deploy` como job separado y no inicia el despliegue si falla.

Los cambios de código IAM no despliegan automáticamente el IAM central. Integra primero la revisión deseada y luego actualiza `iam_source` en `environments/central/services.yml`; el merge de ese PR activa el despliegue central.

`IAM_DEPLOYMENT_CONFIG_JSON` no debe contener secretos. Debe tener estas propiedades string:

```json
{
  "POSTGRES_DB": "iam_service",
  "POSTGRES_USER": "iam_service",
  "DEPLOY_PATH": "/srv/iam-service",
  "DJANGO_ALLOWED_HOSTS": "iam.purpleblue.site,iam",
  "APP_BACKEND_NETWORK": "purpleblue-backend",
  "DJANGO_CSRF_TRUSTED_ORIGINS": "https://iam.purpleblue.site",
  "IAM_JWT_ISSUER": "https://iam.purpleblue.site",
  "IAM_JWT_ACTIVE_KID": "iam-2026-01",
  "IAM_JWT_PUBLIC_KEYS_JSON": "{\"iam-2026-01\":\"-----BEGIN PUBLIC KEY-----\\n...\\n-----END PUBLIC KEY-----\"}",
  "IAM_GATEWAY_EVENT_TIMEOUT_SECONDS": "5",
  "IAM_GOOGLE_CLIENT_ID": "",
  "IAM_GOOGLE_CALLBACK_URL": "https://iam.purpleblue.site/api/v1/auth/google/callback",
  "EMAIL_HOST": "smtp.resend.com",
  "EMAIL_PORT": "587",
  "EMAIL_HOST_USER": "resend",
  "EMAIL_USE_TLS": "true",
  "EMAIL_USE_SSL": "false",
  "EMAIL_TIMEOUT": "8",
  "DEFAULT_FROM_EMAIL": "no-reply@example.com",
  "SECURE_HSTS_SECONDS": "31536000",
  "BACKUP_EXECUTION_MODE": "docker-compose",
  "BACKUP_PROJECT": "iam-service",
  "BACKUP_DATABASES": "iam",
  "BACKUP_DB_IAM_SERVICE": "db",
  "BACKUP_DB_IAM_NAME": "iam_service",
  "BACKUP_DB_IAM_USER": "iam_service",
  "BACKUP_DB_IAM_PASSWORD_ENV": "POSTGRES_PASSWORD",
  "BACKUP_DIR": "/var/backups/iam-service",
  "BACKUP_STORAGE_PROVIDER": "r2",
  "BACKUP_STORAGE_BUCKET": "purpleblue-backups",
  "BACKUP_STORAGE_PREFIX": "iam/central",
  "R2_ENDPOINT_URL": "https://account-id.r2.cloudflarestorage.com",
  "BACKUP_COMPOSE_DIRECTORY": "/srv/iam-service/current",
  "BACKUP_COMPOSE_FILE": "docker-compose.production.yml",
  "BACKUP_COMPOSE_ENV_FILE": "/etc/iam-service/compose.env"
}
```

El builder valida la correspondencia de las claves JWT, URLs HTTPS, red backend, proyecto Compose y configuración de backup antes de transferir el bundle. Ajusta los dominios, claves y valores de backup al ambiente real. El workflow guarda el código en un directorio por SHA y cambia `current` tras guardar el backup previo. Conserva las releases anteriores; limpia las antiguas solo después de revisar el despliegue y confirmar que ya no se necesitan para recuperación.

Si una migración o readiness falla, el job se marca fallido y puede dejar `web` detenido para evitar servir una versión incompatible con la base de datos. La restauración del backup es una operación manual; no se fuerza un rollback de código o datos.

## Variables y secretos del Gateway

Permite que el repo `purpleblue-services` use el workflow del repo privado Gateway en los ajustes de GitHub Actions. El job que llama al workflow de Gateway no puede recibir el Environment `PurpleblueProduction`; por eso sus variables y secretos deben estar en el nivel de repo u organización:

- Variables: `GATEWAY_DEPLOY_HOST`, `GATEWAY_DEPLOY_USER`, `GATEWAY_DEPLOY_PORT`, `GATEWAY_LETSENCRYPT_EMAIL`, `GATEWAY_SOURCE_SHA`, `NGINX_SERVER_VERSION`.
- Secretos: `GATEWAY_SSH_PRIVATE_KEY`, `GATEWAY_SSH_HOST_FINGERPRINT`, `GATEWAY_REDIS_URL`, `GATEWAY_IAM_EVENT_SECRET`, `GATEWAY_REPOSITORY_TOKEN`, `NGINX_REPOSITORY_TOKEN`.

`GATEWAY_IAM_EVENT_SECRET` debe ser igual al secreto `IAM_GATEWAY_EVENT_SECRET` del Environment `PurpleblueProduction`. Configura `GATEWAY_SOURCE_SHA` como SHA completo. La referencia `@main` al workflow reutilizable de Gateway en `deploy-central.yml` es temporal; reemplázala por el SHA completo del workflow publicado antes de habilitar producción.

## Uso desde el workflow de una plataforma

Para una solicitud manual central, ejecuta `Purpleblue central manual backups` con `workflow_dispatch` y escribe IDs separados por coma o `all`. La ejecución conserva en el resumen de Actions el actor, alcance solicitado y autorizado, ambiente, resultado por servicio, destino de almacenamiento, hora UTC y enlace al run. GitHub Actions retiene este registro según la política de retención del repositorio.

El repo caller conserva su manifiesto `purpleblue/backup-targets.yml`. La autorización central debe incluir el repo, ambiente y servicio antes de ejecutar. En el workflow caller, crea un job reusable `pre-deploy` y haz que el job que llama la action de IAM dependa de su éxito:

```yaml
jobs:
  backup-iam:
    uses: steven-mendoza-z/purpleblue-services/.github/workflows/backup.yml@PURPLEBLUE_SERVICES_SHA
    with:
      manifest_path: purpleblue/backup-targets.yml
      environment_id: production
      operation: pre-deploy
      selection: iam

  deploy-iam:
    needs: backup-iam
    environment: agronet-production
    # steps: checkout y action deploy-instance de IAM
```

Define el Environment de despliegue en el manifiesto (`github_environment`) y guarda allí las credenciales de despliegue. Una llamada manual a la operación reusable acepta `selection: all` o una lista explícita; `all` se limita a la intersección de servicios del manifiesto de ese repo/ambiente y la allowlist central. El resumen registra quién inició la ejecución, el ámbito resuelto y el resultado por servicio.

Al llamar la action de IAM dentro del job de despliegue, GitHub entrega a la action los secretos del Environment de la plataforma:

```yaml
jobs:
  deploy-iam:
    runs-on: ubuntu-latest
    environment: agronet-production
    permissions:
      contents: read
    steps:
      - uses: steven-mendoza-z/iam-service/.github/actions/deploy-instance@IAM_ACTION_SHA
        with:
          source_ref: ${{ vars.IAM_SOURCE_SHA }}
          deployment_id: agronet-production
          deploy_path: /srv/purpleblue/iam/agronet-production
          config_dir: /etc/purpleblue/iam/agronet-production
          compose_project_name: iam-agronet-production
          backend_network: agronet-backend
          deployment_config_json: ${{ vars.IAM_DEPLOYMENT_CONFIG_JSON }}
          deploy_host: ${{ vars.DEPLOY_HOST }}
          deploy_user: iam-deploy
          deploy_ssh_port: ${{ vars.DEPLOY_SSH_PORT }}
          deploy_ssh_known_hosts: ${{ vars.DEPLOY_SSH_KNOWN_HOSTS }}
          deploy_ssh_fingerprint: ${{ vars.DEPLOY_SSH_FINGERPRINT }}
          deploy_ssh_private_key: ${{ secrets.DEPLOY_SSH_PRIVATE_KEY }}
          postgres_password: ${{ secrets.POSTGRES_PASSWORD }}
          django_secret_key: ${{ secrets.DJANGO_SECRET_KEY }}
          iam_jwt_private_key: ${{ secrets.IAM_JWT_PRIVATE_KEY }}
          iam_oauth_encryption_key: ${{ secrets.IAM_OAUTH_ENCRYPTION_KEY }}
          iam_gateway_event_secret: ${{ secrets.IAM_GATEWAY_EVENT_SECRET }}
          email_host_password: ${{ secrets.EMAIL_HOST_PASSWORD }}
          iam_google_client_secret: ${{ secrets.IAM_GOOGLE_CLIENT_SECRET }}
          aws_access_key_id: ${{ secrets.AWS_ACCESS_KEY_ID }}
          aws_secret_access_key: ${{ secrets.AWS_SECRET_ACCESS_KEY }}
          backup_alert_webhook_url: ${{ secrets.BACKUP_ALERT_WEBHOOK_URL }}
          iam_repository_token: ${{ secrets.IAM_REPOSITORY_TOKEN }}
```

La configuración JSON de esa plataforma debe tener `DEPLOY_PATH`, `APP_BACKEND_NETWORK`, `BACKUP_PROJECT`, `BACKUP_DIR` y `BACKUP_STORAGE_PREFIX` propios. La action deriva `BACKUP_COMPOSE_DIRECTORY` y `BACKUP_COMPOSE_ENV_FILE` de `deploy_path` y `config_dir`. El proyecto Compose crea un volumen Postgres aislado. La red backend se crea como Docker `internal` si no existe; la action rechaza si ya existe como una red con salida. El caller debe validar su manifiesto y ejecutar la action solo si `iam` está seleccionado.

Para los backups programados por instancia, instala `ops/backup/iam-backup@.service` y `ops/backup/iam-backup@.timer` en el host. Crea antes `/var/backups/purpleblue-iam/<deployment_id>` con propietario `iam-deploy:docker`, configura ese path como `BACKUP_DIR` y habilita `iam-backup@<deployment_id>.timer`. El repo privado `iam-service` debe permitir el checkout desde los repos callers y el token `IAM_REPOSITORY_TOKEN` debe tener solo `contents: read`.

## Gateway con apps de negocio locales (topología 3)

El caller conserva su manifiesto, sus rutas y el despliegue de sus apps de negocio. En `services.yml`, `services` enumera únicamente IDs del catálogo Purpleblue; `platform_services` declara las apps que el caller despliega por su cuenta, como alias Docker y puerto. El caller agrega las rutas de ambos tipos de upstream al mismo `routes.yml` del Gateway.

El workflow de la plataforma debe crear o reutilizar una red backend privada por ambiente. La copia de IAM, el Gateway y cada app de negocio deben conectarse a esa misma red externa. En `routes.yml`, configura `networks.backend` con el nombre Docker de la red y usa `network: backend` en sus upstreams. El alias declarado en `platform_services` debe ser resoluble en esa red y la app debe escuchar en el puerto declarado. La red no se comparte con otras plataformas.

Valida los tres archivos antes de desplegar o modificar recursos del host:

```sh
python scripts/validate_selection.py \
  services/catalog.yml \
  <ruta-caller>/purpleblue/services.yml \
  <ruta-caller>/purpleblue/routes.yml
```

El validador acepta rutas hacia servicios Purpleblue seleccionados solo si alias, puerto y red corresponden al catálogo; acepta rutas hacia apps locales solo si alias y puerto aparecen en `platform_services` y usan la red lógica `backend`. Rechaza upstreams no declarados y conflictos con alias Purpleblue. El Gateway recibe exclusivamente `routes.yml`; el campo `platform_services` no se añade al formato de rutas ni se copia a este repositorio.

El caller conserva el ciclo de vida de las apps locales: construir/publicar su imagen, desplegar Compose, proveer secretos, configurar el audience/permisos de las rutas protegidas y gestionar readiness/rollback. Purpleblue despliega los servicios que el caller seleccionó y el Gateway configurado por las rutas validadas.
