# Purpleblue Infra

Prepara VMs Ubuntu existentes e ofrece un workflow reutilizable para despliegues Docker Compose de Purpleblue. No crea VMs ni recursos de un proveedor cloud.

## Responsabilidades

- `purpleblue-infra` contiene los scripts y workflows de preparación y despliegue, tanto para Purpleblue central como para manifiestos de otros consumidores.
- `purpleblue-deploy` conserva solo su configuración Compose, Gateway y backup, más un workflow llamador que delega en `purpleblue-infra`.
- Cada plataforma es dueña de sus servicios de negocio, rutas, secretos y ciclo de vida.
- La preparación de hosts usa SSH y scripts Bash; no requiere Ansible.

El workflow [`deploy-purpleblue-central.yml`](.github/workflows/deploy-purpleblue-central.yml) despliega los tres archivos de configuración de `purpleblue-deploy`. El workflow reutilizable [`deploy-compose.yml`](.github/workflows/deploy-compose.yml) admite topologías 1, 2 y 3 para consumidores que declaran su propia configuración. Sus contratos, variables, secretos y opciones `refresh`/`rebuild` están en [`docs/compose-deployment.md`](docs/compose-deployment.md). El workflow central limita sus llamadas al repositorio `purpleblue-deploy`; cada consumidor del workflow genérico controla su acceso y sus GitHub Environments.

## Topologías

1. **Central:** servicios Purpleblue compartidos para varias plataformas.
2. **Aislada:** una copia de Purpleblue y un ambiente independiente para la lógica de negocio, cada uno con su propio Gateway y backup.
3. **Integrada:** servicios Purpleblue y servicios de negocio del consumidor comparten Gateway y red privada.

Los ambientes usan VMs existentes. La creación de VMs, redes cloud, firewall e IP/LB depende de elegir un proveedor y no está automatizada aquí.

Para iniciar un consumidor nuevo, copia una de las [plantillas de topología](repo-templates/README.md) y reemplaza los valores de ejemplo.

## Documentación

- [Despliegue Compose](docs/compose-deployment.md)
- [Arquitectura](docs/architecture.md)
- [Requisitos del ecosistema](docs/requirements.md)
- [Preparación y bootstrap](SETUP.md)
