# Imagen de contenedor para el Lambda de la automatizacion OFS.
#
# Se parte de la imagen oficial de Playwright (trae Chromium y TODAS sus
# dependencias del sistema ya instaladas) en vez de una imagen base de
# Lambda (Amazon Linux), porque `playwright install --with-deps` -- la
# forma soportada de instalar esas dependencias -- solo funciona en
# Debian/Ubuntu, no en Amazon Linux.
#
# La version de esta imagen (v1.62.0) y la de "playwright" en
# requirements.txt DEBEN coincidir exactamente: los navegadores quedan
# cacheados por version, y si no coinciden Playwright no encuentra el
# ejecutable de Chromium en tiempo de ejecucion. Si algun dia se sube la
# version en requirements.txt, hay que subir tambien el tag de aqui.
FROM mcr.microsoft.com/playwright/python:v1.62.0-jammy

# Esta imagen no es una de las imagenes base oficiales de Lambda
# (public.ecr.aws/lambda/*), asi que para que el contenedor hable el
# protocolo de invocacion de Lambda hace falta instalar el Runtime
# Interface Client manualmente.
RUN pip install --no-cache-dir awslambdaric

WORKDIR /var/task

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Todos los scripts de la automatizacion (comun_ofs, tomar_capturas,
# enviar_correo_matutino, descargar_ruta_y_subir, lambda_handler,
# listar_buckets, ...). Se copian con *.py para no tener que actualizar
# esta linea cada vez que se agrega un script nuevo.
COPY *.py ./
# Catalogo de referencias del pre-conteo (ov_preconteo.py)
COPY items_catalogo.json ./
# Buckets colindantes para sugerir quién tiene hueco (huecos_vivo.py)
COPY buckets_colindantes.json ./

ENTRYPOINT ["python", "-m", "awslambdaric"]
CMD ["lambda_handler.handler"]
