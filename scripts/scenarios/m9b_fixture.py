"""A notebook with one of each output kind, written as Jupyter would (scripts/scenarios/m9b.sh O)."""

import base64
import sys

import nbformat

PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGP8z8DAwMDAxMDAwMAAAA4MAQHxR5+RAAAAAElFTkSuQmCC"
)
nb = nbformat.v4.new_notebook()
code = nbformat.v4.new_code_cell
nb.cells = [
    nbformat.v4.new_markdown_cell("## Loss by grid size\n\nFrom the **4x4** run."),
    code(
        "print('epoch 3 loss 0.31')",
        outputs=[nbformat.v4.new_output("stream", name="stdout", text="\x1b[32mepoch 3\x1b[0m loss 0.31\n")],
        execution_count=1,
    ),
    code(
        "plot()",
        outputs=[nbformat.v4.new_output("display_data", data={"image/png": PNG, "text/plain": "<Figure>"})],
        execution_count=2,
    ),
    code(
        "df",
        outputs=[
            nbformat.v4.new_output(
                "execute_result",
                data={
                    "text/html": "<table><tr><th>grid</th><th>acc</th></tr><tr><td>4x4</td><td>0.71</td></tr></table><script>parent.document.title='pwned'</script><img src='https://example.invalid/x.png'>"
                },
                execution_count=3,
            )
        ],
        execution_count=3,
    ),
    code(
        "grid['7x7']",
        outputs=[
            nbformat.v4.new_output(
                "error", ename="KeyError", evalue="'7x7'", traceback=["\x1b[0;31mKeyError\x1b[0m: '7x7'"]
            )
        ],
        execution_count=4,
    ),
    code(
        "widget",
        outputs=[
            nbformat.v4.new_output(
                "display_data", data={"application/vnd.jupyter.widget-view+json": {"model_id": "x"}}
            )
        ],
    ),
]
assert base64.b64decode(PNG)
nbformat.write(nb, sys.argv[1])
