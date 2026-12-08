# Arquitectura de Purpleblue Infra

La lista normativa de requisitos del ecosistema está en [requirements.md](requirements.md). Este documento define la responsabilidad de este repositorio y la infraestructura Kubernetes que prepara.

## Responsabilidades

- `purpleblue-infra` prepara la infraestructura subyacente: cluster K3s, nodos, ingress, NetworkPolicy y almacenamiento persistente sobre VMs existentes.
- `purpleblue-deploy` selecciona y despliega servicios Purpleblue, Gateway y sus versiones/configuración. Su estado activo sigue siendo arquitectura 1 en un servidor, una instancia por servicio y sin réplicas.
- Cada plataforma conserva en su repo sus servicios de negocio, manifiestos, rutas, secretos y ciclo de vida.
- Los repos de IAM, Gateway y demás servicios conservan el código fuente y los artefactos desplegables.

`purpleblue-infra` no instala ni configura los workloads de aplicaciones. Preparar K3s no cambia el destino actual de `purpleblue-deploy`.

## Topologías que debe permitir la infraestructura

1. **Servicios centrales:** un ambiente Purpleblue aloja Gateway y servicios compartidos para varias plataformas.
2. **Copia aislada:** cada plataforma usa una instalación y ambiente independientes con los servicios Purpleblue que seleccione.
3. **Gateway compartido con lógica local:** una plataforma integra servicios Purpleblue y sus propias aplicaciones en un ambiente/red privada común.

Estas topologías describen el objetivo del ecosistema, no workflows que ejecute este repositorio. Las aplicaciones se despliegan desde `purpleblue-deploy` o desde el repo propietario de la plataforma.

## Capacidad Kubernetes

El bootstrap Ansible prepara un cluster K3s con un control plane y cero o más agentes. El control plane único es un punto de falla; HA del control plane y creación de VMs, redes, firewall, IP pública o load balancer cloud no están incluidos mientras no se elija proveedor.

Kubernetes permite ubicar cada workload de forma independiente mediante labels, node selectors, affinity y reglas de distribución. Sus réplicas se pueden ejecutar en el mismo host o repartirse entre hosts. El bootstrap coloca labels declarados en el inventario, instala Traefik/ServiceLB para ingress y Longhorn para volúmenes persistentes. Los repos de despliegue decidirán luego la ubicación y escala de cada aplicación.

Réplicas co-localizadas permiten escala lógica, pero no sobreviven a la pérdida del host. Para tolerancia física, las réplicas de cómputo y de datos necesitan nodos, discos y dominios de fallo distintos. La réplica de almacenamiento Longhorn es independiente de la cantidad de Pods; PostgreSQL requiere además una estrategia propia de HA/replicación.

## Límites y estado actual

- El playbook configura VMs Ubuntu/Debian ya creadas; no crea infraestructura cloud.
- No instala IAM, ERP, Gateway ni lógica de negocio.
- No crea namespaces/RBAC de workloads ni entrega el kubeconfig administrador a repos de despliegue.
- `kubernetes/` y los workflows de workloads que aún aparecen en este repo son prototipos heredados. Deben trasladarse y revisarse en el repositorio de despliegue antes de usarse.
- `purpleblue-deploy` conserva por ahora su despliegue actual: un solo servidor, una instancia por servicio y sin réplicas.
