# Rendimiento de la IA local (VM de 7,6 GB, 4 CPU, sin GPU)

## Qué hace ahora el programa

- Las preguntas claras no llaman al modelo: ventas, gastos, cobranza y productos en el panel; carta, precios, horarios y estado del pedido en el bot.
- Las demás llaman al modelo como máximo 3 veces (en el panel, normalmente 1).
- Una consulta al modelo a la vez por proceso. Bot y panel son procesos distintos: para que tampoco coincidan entre sí, configurá `OLLAMA_NUM_PARALLEL=1` (abajo).
- Antes de llamar al modelo se mira la memoria disponible (`/proc/meminfo`). Si no alcanza, responde sin IA.
- Cada llamada tiene plazo; al vencer, responde «Estoy tardando más de lo normal…».
- El modelo, los embeddings y el índice del PDF se abren en la primera pregunta que los necesita. El PDF se reindexa solo si cambió.

| Variable | Qué limita | Por defecto | Rango |
|---|---|---|---|
| `POLLOSMART_OLLAMA_MODEL` | Modelo del panel y del bot | `qwen2.5:7b` | |
| `POLLOSMART_AI_MAX_STEPS` | Pasos del agente | `3` | 1–3 |
| `POLLOSMART_AI_MAX_TOKENS` | Largo de cada respuesta (`num_predict`) | `384` | 64–1024 |
| `POLLOSMART_AI_CONTEXT` | Contexto (`num_ctx`) | `4096` | 1024–8192 |
| `POLLOSMART_AI_TIMEOUT` | Segundos de plazo | `60` panel, `35` bot | 5–600 |
| `POLLOSMART_AI_MIN_FREE_MB` | Memoria libre mínima para llamar al modelo; `0` apaga el control | según el modelo | |
| `POLLOSMART_AI_THREADS` | CPUs que usa el modelo (`num_thread`); `0` deja que Ollama use todas | CPUs menos 2 (aquí, 2) | 0–64 |

El mínimo por defecto se estima con el tamaño que dice el nombre (0,7 GB por cada mil millones de parámetros más 0,8 GB): `qwen2.5:7b` pide 5.700 MB y `qwen2.5:1.5b`, 1.850 MB.

**Ojo:** en esta VM, en reposo, hay unos 5 GB disponibles. Con `qwen2.5:7b` las preguntas abiertas se responden sin IA. Es a propósito: ese modelo es el que congela la VM.

## Modelo recomendado para esta VM

`qwen2.5:1.5b` (986 MB, ya descargado, admite herramientas). No se midió la calidad de sus respuestas; probalo con tus preguntas.

```bash
export POLLOSMART_OLLAMA_MODEL=qwen2.5:1.5b   # en la terminal del panel y en la del bot
```

`deepseek-r1:1.5b` no admite herramientas y no sirve para el asistente.

## Comandos para correr vos (el programa no ejecuta ninguno)

### Medir antes y después

```bash
free -h
ollama ps          # modelos cargados, memoria y contexto
swapon --show
```

### Más RAM para la VM (VirtualBox, en el equipo anfitrión, con la VM apagada)

```bash
VBoxManage list vms
VBoxManage modifyvm "NOMBRE_DE_LA_VM" --memory 12288   # dejá al anfitrión al menos 4 GB
```

### earlyoom (cierra un proceso antes de que la VM se congele)

Ya está instalado y activo. Para que elija primero a Ollama y no al escritorio:

```bash
sudo nano /etc/default/earlyoom
# EARLYOOM_ARGS="-r 3600 -m 5 -s 10 --prefer '^(ollama|llama-server)$' --avoid '^(Xorg|gnome-shell|sshd)$'"
sudo systemctl restart earlyoom
journalctl -u earlyoom -n 20
```

### Swap

Ya hay 12 GB en disco y 256 MB comprimidos (zram): no hace falta agregar. Para usar menos el disco:

```bash
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-swappiness.conf
sudo sysctl --system
```

### Configuración de Ollama

```bash
sudo systemctl edit ollama
```

```ini
[Service]
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_KEEP_ALIVE=2m"
```

```bash
sudo systemctl daemon-reload && sudo systemctl restart ollama
```

Si usás el bot en modo `rag`, poné `OLLAMA_MAX_LOADED_MODELS=2`: usa el modelo y el de embeddings en cada pregunta, y con 1 los carga y descarga cada vez.

### Ollama en el equipo anfitrión

El programa solo acepta Ollama por `http` en `127.0.0.1` (o por HTTPS), así que usá un túnel SSH. En el anfitrión hace falta Ollama con el modelo y un servidor SSH. En la VM:

```bash
sudo systemctl stop ollama                                  # libera el puerto y la memoria
ssh -N -L 11434:127.0.0.1:11434 USUARIO@10.0.2.2            # 10.0.2.2: anfitrión con red NAT de VirtualBox
export POLLOSMART_AI_MIN_FREE_MB=0                          # el modelo ya no ocupa memoria de la VM
```

Dejá el túnel abierto mientras uses el bot o el panel. Para volver: cerralo y `sudo systemctl start ollama`.

## Medido en esta VM con `qwen2.5:1.5b` (10 de diciembre de 2026, base ficticia)

- Preguntas claras del panel y carta, precios y horarios del bot: menos de 1 s.
- Pregunta abierta del panel: 48 s (lee unas 1.700 palabras cortas o «tokens» a 77 por segundo y escribe a 25). No consultó ningún dato.
- Pregunta abierta del bot: superó los 35 s y respondió «Estoy tardando…».
- Memoria: el modelo ocupa 1,2 GB y el de embeddings 0,4 GB; quedaron 2,9 GB disponibles.

Para darle más tiempo al bot y respuestas más cortas (no se midió si alcanza):

```bash
export POLLOSMART_AI_TIMEOUT=90 POLLOSMART_AI_MAX_TOKENS=192
```

## Si la VM entera se congela

**Ojo antes de probar con el modelo real:** guardá tu trabajo. Con 4 hilos, en una segunda prueba la primera pregunta abierta no respondió: las 4 CPU quedaron trabadas hasta 184 s, el sistema cerró servicios y hubo que apagar la VM. Desde entonces el programa usa 2 hilos por defecto. **No se probó con Ollama real**: puede que no alcance y, con la mitad de CPU, las respuestas abiertas tardarán más (quizá más que el plazo).

Para limitar además a Ollama desde el sistema (lo corrés vos), en `sudo systemctl edit ollama`:

```ini
[Service]
CPUQuota=200%
Nice=10
```

El mismo día el núcleo del sistema registró tres veces CPUs trabadas entre 80 y 149 s, una de ellas sin Ollama trabajando y con memoria libre. Eso apunta a la virtualización o al equipo anfitrión más que a la memoria, aunque no está confirmado. Para ver si volvió a pasar:

```bash
journalctl -k | grep -E "soft lockup|rcu.*stall"
```

En el anfitrión revisá: que no esté suspendiendo ni en modo de ahorro de energía; que VirtualBox no muestre el ícono de la tortuga (si el anfitrión es Windows, Hyper-V y «Integridad de memoria» lo vuelven muy lento); y probá la VM con 2 o 3 CPU en vez de 4.

## Límites

- La calidad de las respuestas abiertas de `qwen2.5:1.5b` es baja; las cifras salen de las preguntas claras.
- El modo `intelligent` (HTTP) conserva su plazo de 3 s y no pasa por el control de memoria.
- Si el modelo ya está cargado queda menos memoria disponible y el control puede rechazar una consulta que habría entrado; bajá `POLLOSMART_AI_MIN_FREE_MB` si pasa seguido.
