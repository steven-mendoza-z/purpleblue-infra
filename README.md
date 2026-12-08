# Purpleblue Infra

Repositorio para construir y mantener la infraestructura base que permite desplegar las topologías Purpleblue: VMs, red, Kubernetes/K3s, CNI, ingress, almacenamiento y políticas comunes del cluster. No decide qué versión de IAM, Gateway ni de la lógica de negocio se instala.

`purpleblue-deploy` es el dueño del ciclo de vida de aplicaciones y aplica la arquitectura seleccionada. Su estado actual es arquitectura 1 en un servidor, con una instancia de cada servicio y sin réplicas. La configuración de workloads, releases, rutas y backups que pertenecen a ese despliegue deben vivir y ejecutarse desde `purpleblue-deploy`.

La separación deseada es:

| Repo | Responsabilidad |
| --- | --- |
| `purpleblue-infra` | Aprovisionar hosts/cluster, redes, CNI con NetworkPolicy, ingress, CSI/storage y capacidades para ubicar workloads en uno o varios hosts. |
| `purpleblue-deploy` | Desplegar y operar los servicios Purpleblue y sus versiones/configuración. Hoy arquitectura 1: un servidor, una instancia por servicio, sin réplicas. |
| Repositorios de servicios | Construir/publicar las imágenes y mantener el código y los charts propios de cada servicio. |

El aprovisionamiento de `purpleblue-infra` debe producir la capacidad de cluster y los datos de conexión que `purpleblue-deploy` consume mediante configuración protegida; no debe copiar credenciales a Git ni desplegar las aplicaciones.

Los requisitos funcionales y operativos del ecosistema están consolidados en [docs/requirements.md](docs/requirements.md); la arquitectura y los flujos actuales se describen en [docs/architecture.md](docs/architecture.md).

Para la base de infraestructura y la separación de responsabilidades, sigue [SETUP.md](SETUP.md).

El bootstrap ejecutable del cluster está en [ansible/README.md](ansible/README.md). Configura hosts ya creados; la creación de VMs, firewall, IP pública/LB y el CSI de cada proveedor se integran cuando se elija el proveedor.

## Topologías objetivo

- **Central (infraestructura 1):** Purpleblue mantiene servicios comunes en un ambiente central para que varias plataformas los consuman por el Gateway.
- **Por plataforma (infraestructura 2):** cada consumidor puede tener un ambiente aislado y seleccionar servicios Purpleblue.
- **Gateway compartido (infraestructura 3):** una plataforma puede integrar servicios Purpleblue y su propia lógica local detrás de un Gateway común en una red privada.

Estas topologías describen el objetivo funcional, no workflows operativos de `purpleblue-infra`. Este repositorio prepara la infraestructura; la selección, instalación y operación de aplicaciones pertenecen a `purpleblue-deploy` o al repo consumidor.

El objetivo de infraestructura es soportar Kubernetes con placement independiente por workload y escalado lógico configurable. Eso no cambia el despliegue activo: `purpleblue-deploy` seguirá usando un solo servidor y sin réplicas hasta que se decida habilitar el modo multi-host. La guía [SETUP.md](SETUP.md) documenta las responsabilidades y prerequisitos.

## Configuración por plataforma

Cada plataforma mantiene su configuración de servicios y rutas en su propio repositorio. Los ejemplos de esta sección ilustran ese contrato; el bootstrap Ansible no los consume ni despliega aplicaciones. `purpleblue-infra` no guarda manifiestos específicos de Agronet ni de otros consumidores.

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

## Configuración central heredada (prototipo)

El workflow [deploy-central.yml](.github/workflows/deploy-central.yml) y los manifiestos centrales son artefactos heredados de despliegue de aplicaciones. No forman parte del bootstrap Kubernetes de `purpleblue-infra` ni se deben tomar como pipeline operativo de este repositorio. El despliegue activo de aplicaciones sigue siendo responsabilidad de `purpleblue-deploy`.

Los detalles de la configuración IAM/Gateway se conservan como referencia durante la separación. `purpleblue-infra` no instala esos servicios.

## Estado de despliegue

El workflow de despliegue central y la acción reusable de IAM que aparecen en este repo son prototipos/artefactos heredados; no son la operación vigente de `purpleblue-deploy`. La composición del workflow caller por plataforma también pertenece al repo consumidor. El catálogo no incluye todavía un artefacto desplegable para ERP.

IAM se expone a través del Gateway en la red privada del ambiente. No debe publicar `VIRTUAL_HOST` ni un puerto del host. Los endpoints de JWKS y API conservan el hostname HTTPS público de la plataforma, pero el Gateway usa el upstream privado para evitar una llamada de vuelta al proxy.

## Backups de servicios

`backup/authorizations.yml`, `.github/workflows/backup.yml` y los manifiestos de objetivos se conservan como prototipo heredado de operación de backups multiobjetivo. No forman parte del bootstrap del cluster y requieren traslado/revisión junto con los workflows de aplicaciones.

La configuración y los procedimientos detallados de backups deben residir en el repo que opera los servicios y bases. El cluster provee almacenamiento persistente para locks/PVC si el diseño de despliegue futuro lo requiere.
