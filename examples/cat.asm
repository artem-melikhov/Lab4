; Каждый байт, включая NUL, сразу выводится; EOF останавливает выполнение внутри getc
.text
.global _start
.extern getc, putc
_start:
    call getc
    call putc
    j _start
