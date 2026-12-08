# Bootstrap de infraestructura Purpleblue

Este repositorio contiene dos playbooks independientes: `compose-host.yml` prepara el host Compose vigente de arquitectura 1, y `site.yml` prepara el clúster K3s para la migración futura a Kubernetes.

## Host Docker Compose de arquitectura 1

`compose-host.yml` instala una versión exacta de Docker Engine/Compose, habilita Docker, crea el usuario de despliegue y configura su llave pública. No instala ni actualiza IAM, Gateway ni backup-sys.

1. Copia `inventory/production/hosts.example.yml` a `hosts.yml` y configura el host bajo `compose_hosts`.
2. En `group_vars/compose_hosts.yml`, fija las cuatro versiones de paquetes exactas que existan para la distribución/codename de la VM.
3. Copia `group_vars/vault.yml.example` a `group_vars/vault.yml` y establece la llave SSH pública de despliegue en `vault_purpleblue_deploy_authorized_key`. Cifra el archivo con Ansible Vault.
4. Instala la colección requerida y ejecuta:

   ```sh
   ansible-galaxy collection install -r requirements.yml
   ansible-playbook -i inventory/production/hosts.yml compose-host.yml --limit compose_hosts --ask-vault-pass
   ```

El usuario de despliegue tiene acceso al daemon Docker y sudo sin contraseña porque los workflows de aplicación instalan artefactos y unidades del host. Trata la llave privada y el Environment de producción como credenciales administrativas. Las versiones de paquetes deben coincidir con la distribución/codename del host; el playbook falla si no se declaran explícitamente.

## Bootstrap del cluster K3s

Este playbook configura hosts Ubuntu/Debian ya creados por el proveedor. Instala un control plane K3s, agrega cero o más agentes, conserva NetworkPolicy habilitado, activa cifrado de Secrets en reposo y etiqueta los nodos. K3s incluye Traefik como controlador Ingress y ServiceLB; Longhorn aporta StorageClass persistente con modos RWO/RWX.

La capa que crea las VMs, subredes, firewall e IP/LB pública sigue separada. No hay recursos cloud en este playbook porque el proveedor no está fijado; Longhorn usa los discos locales disponibles en los hosts.

## Topología

- `k3s_servers`: exactamente un host. Para el despliegue actual de un servidor, el propio control plane puede alojar workloads. Para capacidad multi-VM, agrega hosts a `k3s_agents`.
- `purpleblue_node_labels`: define labels Kubernetes por host. Se puede usar un label compartido para permitir co-location, o pools diferentes para separar workloads.
- La alta disponibilidad del control plane no está incluida. Un solo server significa que la API y el estado del cluster tienen un punto único de falla.

## Preparación

1. Copia `inventory/production/hosts.example.yml` a `hosts.yml` y reemplaza las IPs por direcciones privadas alcanzables entre todos los nodos.
2. Revisa `group_vars/all.yml`: K3s está fijado a `v1.37.3+k3s1` y Longhorn a `1.13.0`. `longhorn_replica_count` controla copias de datos por volumen y `longhorn_system_replica_count` controla las réplicas lógicas de componentes de control de Longhorn. Ambos pueden ejecutarse en el mismo host; esto no da tolerancia a fallos físicos. Para resiliencia, distribúyelos entre nodos/zonas con discos y capacidad, y define dominios de fallo adecuados. No se actualiza una instalación existente con este playbook.
3. Crea el token y guárdalo cifrado con Ansible Vault:

   ```sh
   cp group_vars/vault.yml.example group_vars/vault.yml
   ansible-vault encrypt group_vars/vault.yml
   ```

4. Abre TCP 6443 desde todos los nodos hacia el server; con el Flannel VXLAN predeterminado, abre UDP 8472 entre nodos. Para tráfico público, permite TCP 80/443 a los nodos que ServiceLB elija. Limita el API 6443 a nodos y redes administrativas.
5. Confirma que los hosts usan systemd y Ubuntu/Debian, tienen salida HTTPS para descargar K3s y la chart, y pueden usar `sudo` por SSH.

## Ejecutar

Desde `purpleblue-infra/ansible` con Ansible instalado:

```sh
ansible-playbook -i inventory/production/hosts.yml site.yml --ask-vault-pass
```

El kubeconfig administrador permanece en `/etc/rancher/k3s/k3s.yaml` en el server. No lo copies a GitHub ni lo entregues a `purpleblue-deploy`; ese repo debe usar credenciales namespaced con permisos acotados.

## Red, ingress y almacenamiento

- K3s incluye un controlador de `NetworkPolicy`; no desactives esa función. Traefik procesa los recursos Kubernetes `Ingress` y ServiceLB publica sus puertos 80/443 en los nodos elegibles.
- La IP pública, DNS y el firewall que permite 80/443 los proporciona la capa de red del entorno. En multi-host, usa un balanceador externo o DNS/health checks para repartir tráfico entre nodos saludables.
- Longhorn crea la StorageClass por defecto `longhorn` y conserva `local-path` como opción explícita no predeterminada. Longhorn usa volúmenes replicados entre nodos y ofrece RWX a través de NFSv4.1; el playbook instala `open-iscsi`, NFS client, `cryptsetup` y `dmsetup` en Ubuntu/Debian. Verifica también los requisitos de red y disco de Longhorn antes de producción.
- Con un solo host, `longhorn_replica_count: 1` no da redundancia de datos ante la pérdida de ese host. Para multi-host sube ese valor y confirma que cada nodo Longhorn tiene disco y capacidad. Las réplicas Longhorn son copias de almacenamiento; no equivalen a réplicas de IAM, Gateway ni PostgreSQL.
- No se escala PostgreSQL aumentando réplicas. La replicación/HA de datos requiere una solución de base de datos aparte.

## Estado

Este bootstrap construye el cluster base de `purpleblue-infra`. No despliega IAM, Gateway ni servicios locales. El despliegue vigente de arquitectura 1 sigue en `purpleblue-deploy`, un servidor y sin réplicas; la adopción de Kubernetes por ese repo es un cambio posterior y explícito.

