"""Build the two offline encoders once. The desktop app never imports ONNX tooling."""
from pathlib import Path
import hashlib
import shutil
import onnx

ROOT = Path(__file__).resolve().parent
source = ROOT / "model-src"
dest = ROOT / "assets"
dest.mkdir(exist_ok=True)
model = source / "model_quantized.onnx"
with model.open("rb") as f:
    if hashlib.file_digest(f, "sha256").hexdigest() != "a2c2849329eafb24100acec5a9421a39f8cb445296444c5c98855b69e5e7a751":
        raise ValueError("下载的模型与指定版本校验值不符")
network = onnx.load(model)
for side in ["image", "text"]:
    graph = network.graph
    output = next(x for x in graph.output if x.name == side + "_embeds")
    needed, nodes = {output.name}, []
    for node in reversed(graph.node):
        if needed.intersection(node.output):
            nodes.append(node)
            needed.update(node.input)
    branch = onnx.helper.make_graph(list(reversed(nodes)), side,
        [x for x in graph.input if x.name in needed], [output],
        [x for x in graph.initializer if x.name in needed])
    encoder = onnx.helper.make_model(branch, opset_imports=network.opset_import,
                                     ir_version=network.ir_version)
    onnx.checker.check_model(encoder)
    onnx.save(encoder, dest / (side + ".onnx"))
    print(side, [x.name for x in branch.input], len(branch.node))
shutil.copyfile(source / "tokenizer.json", dest / "tokenizer.json")
