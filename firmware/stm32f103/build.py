"""Build the bare-metal F103 experiment with any compatible Arm GNU toolchain."""
import argparse
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--gcc", default="arm-none-eabi-gcc")
parser.add_argument("--out", required=True, type=Path)
parser.add_argument("--profile", type=Path)
parser.add_argument("--ram-internal", action="store_true", help="Sample VREFINT from SRAM")
args = parser.parse_args()
if args.ram_internal and args.profile:
    parser.error("--ram-internal uses the internal VREFINT profile")
dest = args.out.resolve()
dest.mkdir(parents=True, exist_ok=True)
flags = ["-mcpu=cortex-m3", "-mthumb", "-std=c11", "-Os", "-ffreestanding",
         "-ffunction-sections", "-fdata-sections", "-Wall", "-Wextra", "-Werror"]
if args.profile:
    flags += [f'-DACQ_PROFILE_PATH="{args.profile.resolve().as_posix()}"']
linker_script = "memory.ld"
if args.ram_internal:
    flags += ["-DACQ_INTERNAL_SMOKE"]
    linker_script = "memory-ram.ld"
elf = dest / "acq-f103.elf"
subprocess.run([args.gcc, *flags, "-I", str(root.parent/"common"), "-nostdlib",
                "-Wl,--gc-sections", f"-Wl,-Map={dest/'acq-f103.map'}", "-T", str(root/linker_script),
                str(root/"startup.S"), str(root/"main.c"), "-lgcc", "-o", str(elf)], check=True)
gcc_path = Path(args.gcc)
objcopy = str(gcc_path.with_name("arm-none-eabi-objcopy" + gcc_path.suffix))
subprocess.run([objcopy, "-O", "binary", str(elf), str(dest/"acq-f103.bin")], check=True)
print(elf)
