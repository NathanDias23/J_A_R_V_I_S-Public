# Rosto / Interface Customizada do JARVIS

Para substituir o núcleo holográfico padrão por uma imagem ou avatar próprio sem alterar nenhum código:

1. Coloque sua imagem nesta pasta com o nome **`custom_face.png`** (também aceitos: `.jpg`, `.jpeg`, `.webp`, `.gif`, `.svg`), **ou**
2. Defina o caminho no arquivo `.env`:
   ```env
   UI_CUSTOM_FACE_PATH=C:/caminho/para/sua_imagem.png
   ```
3. Ou use o botão **"Trocar Rosto"** diretamente na barra superior do HUD.

Os anéis energéticos de estado (`idle`, `listening`, `thinking`, `executing`, `speaking`) continuarão reagindo dinamicamente ao redor da sua imagem.
