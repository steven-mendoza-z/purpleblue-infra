# Preparación de Purpleblue Infra

Los workflows de `purpleblue-infra` preparan VMs Ubuntu existentes y despliegan Docker Compose. `purpleblue-deploy` llama al workflow central; los demás consumidores pueden usar el workflow genérico para topologías 1, 2 y 3. Para configurar un consumidor, sigue [`docs/compose-deployment.md`](docs/compose-deployment.md): define el manifiesto en su repo, limita quién puede ejecutar Actions y protege los GitHub Environments con sus variables y secretos.

## Host Compose

El workflow ejecuta [`scripts/prepare_compose_host.sh`](scripts/prepare_compose_host.sh) por SSH. El host debe usar Ubuntu con systemd, tener una cuenta de despliegue con sudo sin contraseña y aceptar la clave pública correspondiente. El script fija versiones de Docker/Compose y prepara las cuentas y rutas requeridas.

El workflow genérico valida el manifiesto antes de abrir SSH, prepara el host, instala configuración de backup, ejecuta `pre-deploy` para servicios con datos y despliega las versiones seleccionadas. `refresh` vuelve a aplicar configuración runtime; `rebuild` reconstruye servicios declarados como `build`. El workflow central llama a los mismos scripts de preparación y mantiene la orquestación específica de Purpleblue central.

El workflow opera sobre VMs existentes; no crea VMs, subredes, reglas cloud, IP pública ni balanceadores. Esos recursos se integrarán cuando se elija proveedor.
