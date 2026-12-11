# Arquitectura de Purpleblue Infra

La lista normativa de requisitos del ecosistema está en [requirements.md](requirements.md). Este documento define la responsabilidad de este repositorio y la infraestructura base que prepara.

## Responsabilidades

- `purpleblue-infra` prepara hosts Docker Compose sobre VMs existentes y ejecuta workflows de despliegue reutilizables.
- `purpleblue-deploy` selecciona y despliega servicios Purpleblue, Gateway y sus versiones/configuración. Su estado activo sigue siendo arquitectura 1 en un servidor, una instancia por servicio y sin réplicas.
- Cada plataforma conserva en su repo sus servicios de negocio, manifiestos, rutas, secretos y ciclo de vida.
- Los repos de IAM, Gateway y demás servicios conservan el código fuente y los artefactos desplegables.

El workflow reusable Compose valida y orquesta los servicios declarados por el repo consumidor.

## Topologías que debe permitir la infraestructura

1. **Servicios centrales:** un ambiente Purpleblue aloja Gateway y servicios compartidos para varias plataformas.
2. **Copia aislada:** cada plataforma usa una instalación y ambiente independientes con los servicios Purpleblue que seleccione.
3. **Gateway compartido con lógica local:** una plataforma integra servicios Purpleblue y sus propias aplicaciones en un ambiente/red privada común.

El workflow reusable Compose prepara estas topologías en hosts existentes. Cada repositorio consumidor declara sus servicios y deployments en su manifiesto, y controla quién puede ejecutarlo y qué GitHub Environments protege. El repo consumidor sigue siendo dueño de su Compose y sus aplicaciones.

## Límites y estado actual

- Los scripts configuran VMs Ubuntu ya creadas; no crean infraestructura cloud.
- No instala IAM, ERP, Gateway ni lógica de negocio.
- `purpleblue-deploy` conserva los tres archivos de configuración y un workflow llamador pequeño; los scripts y la orquestación viven en `purpleblue-infra`.
