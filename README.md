# Purpleblue Infra

Repositorio para preparar VMs existentes y orquestar despliegues Compose de las topologías Purpleblue. Incluye un bootstrap SSH de Docker, un bootstrap Ansible de K3s, redes privadas y públicas, validación de manifiestos y un workflow reusable para desplegar servicios versionados. No crea recursos cloud ni decide por los consumidores qué servicios instalar.

`purpleblue-deploy` es el dueño del ciclo de vida de aplicaciones y aplica la arquitectura seleccionada. Su estado actual es arquitectura 1 en un servidor, con una instancia de cada servicio y sin réplicas. La configuración de workloads, releases, rutas y backups que pertenecen a ese despliegue deben vivir y ejecutarse desde `purpleblue-deploy`.

La separación deseada es:

| Repo | Responsabilidad |
| --- | --- |
| `purpleblue-infra` | Preparar VMs existentes y ejecutar el workflow reusable de Compose contra manifiestos autorizados. Kubernetes/K3s queda como camino separado. |
| `purpleblue-deploy` | Declarar y operar los servicios centrales Purpleblue; hoy arquitectura 1, una instancia por servicio y sin réplicas. |
| Repositorios de servicios | Mantener código, Compose y revisiones desplegables de cada servicio. |

La conexión de despliegue, el inventario operativo y los secretos viven en GitHub Environments protegidos. El workflow no guarda esos valores en Git; los transfiere al host solo para configurar y ejecutar cada servicio.

Los requisitos funcionales y operativos del ecosistema están consolidados en [docs/requirements.md](docs/requirements.md); la arquitectura y los flujos actuales se describen en [docs/architecture.md](docs/architecture.md).

Para la base de infraestructura y la separación de responsabilidades, sigue [SETUP.md](SETUP.md).

El bootstrap ejecutable del cluster está en [ansible/README.md](ansible/README.md). Configura hosts ya creados; la creación de VMs, firewall, IP pública/LB y el CSI de cada proveedor se integran cuando se elija el proveedor.

## Topologías objetivo

- **Central (infraestructura 1):** Purpleblue mantiene servicios comunes en un ambiente central para que varias plataformas los consuman por el Gateway.
- **Por plataforma (infraestructura 2):** cada consumidor puede tener un ambiente aislado y seleccionar servicios Purpleblue.
- **Gateway compartido (infraestructura 3):** una plataforma puede integrar servicios Purpleblue y su propia lógica local detrás de un Gateway común en una red privada.

El workflow reusable [deploy-compose.yml](.github/workflows/deploy-compose.yml) consume estas topologías desde un manifiesto del repositorio caller. `purpleblue-deploy` declara el caso 1; los casos 2 y 3 se habilitan para repositorios incorporados a la allowlist central. Consulta [docs/compose-deployment.md](docs/compose-deployment.md) para el contrato, la configuración de GitHub y las opciones de refresh/rebuild.

El objetivo de infraestructura es soportar Kubernetes con placement independiente por workload y escalado lógico configurable. Eso no cambia el despliegue activo: `purpleblue-deploy` seguirá usando un solo servidor y sin réplicas hasta que se decida habilitar el modo multi-host. La guía [SETUP.md](SETUP.md) documenta las responsabilidades y prerequisitos.

## Configuración por plataforma

Cada plataforma mantiene su configuración de servicios y rutas en su propio repositorio. Los manifiestos autorizados son consumidos por el workflow reusable; `purpleblue-infra` no guarda manifiestos específicos de Agronet ni de otros consumidores.

El manifiesto de servicios del caller declara una lista explícita:

```yaml
version: 1
platform_id: <platform-id>
environment: production
gateway:
  project_id: <isolated-compose-project>
revisions:
  iam_action: <full-40-character-commit-sha>
  iam_source: <full-40-character-commit-sha>
  gateway: <full-40-character-commit-sha>
services:
  - iam
```

El archivo de rutas del caller declara los hosts y upstreams del Gateway de esa plataforma. La selección se valida contra [`services/catalog.yml`](services/catalog.yml). Cada ruta puede dirigirse a un servicio Purpleblue seleccionado o a una app de negocio local declarada en `platform_services`; cualquier otro upstream se rechaza. `iam` está disponible como servicio existente. `erp` queda reservado hasta que su repositorio aporte una imagen o un workflow de despliegue consumible. Solo la selección central vive en `environments/central/services.yml` y `environments/central/routes.yml`.

Para la topología 3, agrega los alias DNS y puertos de las apps locales al manifiesto del repo de la plataforma. Configura su despliegue para conectarlas a la red Docker externa indicada como `networks.backend` en las rutas del Gateway. El `service` de `platform_services` debe coincidir con el nombre DNS/alias que la app anuncia en esa red. El repo de la plataforma conserva sus Compose, código, secretos y workflow; `purpleblue-services` solo declara la allowlist necesaria para validar las rutas.

Ejemplo de selección en el repo de una plataforma:

```yaml
version: 1
platform_id: agronet
environment: production
gateway:
  project_id: agronet-production
revisions:
  iam_action: <full-40-character-commit-sha>
  iam_source: <full-40-character-commit-sha>
  gateway: <full-40-character-commit-sha>
services:
  - iam
platform_services:
  - service: inventory-api
    port: 8080
```

El `routes.yml` correspondiente puede combinar ambos tipos de upstream. El Gateway solo recibe este archivo de rutas; `platform_services` pertenece al manifiesto de selección:

```yaml
version: 1
project_id: agronet-production
environment: production
networks:
  proxy: nginx-proxy-net
  backend: agronet-backend
  control: gateway-control-net
public_hosts:
  - api.agronet.example
  - iam.agronet.example
iam:
  issuer: https://iam.agronet.example
  jwks_url: http://iam:8000/.well-known/jwks.json
  api_base_url: https://iam.agronet.example
routes:
  - id: iam-api
    hosts: [iam.agronet.example]
    path_prefix: /api/iam
    methods: [GET, POST]
    upstream:
      service: iam
      port: 8000
      path_prefix: /api/v1
      network: backend
    auth: iam
  - id: inventory-api
    hosts: [api.agronet.example]
    path_prefix: /api/inventory
    methods: [GET, POST]
    upstream:
      service: inventory-api
      port: 8080
      path_prefix: /
      network: backend
    auth: required
    audience: inventory-api
```

## Workflows anteriores

Los workflows y manifiestos anteriores de despliegue central/Kubernetes se mantienen por compatibilidad y referencia. Los despliegues Compose nuevos usan [deploy-compose.yml](.github/workflows/deploy-compose.yml) y el manifiesto del repositorio caller.

La selección de IAM/Gateway y otros servicios se controla con `infrastructure/deployment-authorizations.yml`; sus valores y credenciales se proporcionan mediante el GitHub Environment autorizado.

## Estado de despliegue

El manifiesto caller fija el repositorio, SHA y configuración por servicio. Servicios `build: true` se construyen desde el source checkout; servicios `build: false` se descargan como imágenes. Cada repositorio consumidor mantiene su workflow caller.

IAM se expone a través del Gateway en la red privada del ambiente. No debe publicar `VIRTUAL_HOST` ni un puerto del host. Los endpoints de JWKS y API conservan el hostname HTTPS público de la plataforma, pero el Gateway usa el upstream privado para evitar una llamada de vuelta al proxy.

## Backups de servicios

Las autorizaciones de backup anteriores se mantienen como prototipo heredado. El workflow Compose actual instala perfiles por servicio declarados en el manifiesto caller y ejecuta `pre-deploy` antes de una actualización cuando existe un volumen de datos.

La configuración y los procedimientos detallados de backups deben residir en el repo que opera los servicios y bases. El cluster provee almacenamiento persistente para locks/PVC si el diseño de despliegue futuro lo requiere.
