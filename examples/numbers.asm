; Числовые процедуры сохраняют r8…r13, sp и ra при обычном возврате
.text
.global read_hex64, write_hex64, add64, sub64
.extern getc, putc, puts

; Ровно 16 шестнадцатеричных цифр и LF: r1 — младшее слово, r2 — старшее, r3 — статус
; Ошибочная запись дочитывается до LF, возвращается 0/0/1; при EOF выполнение IN останавливается
read_hex64:
    push ra
    push r8
    push r9
    push r10
    push r11
    li r8, 0
    li r9, 0
    li r10, 0
    li r11, 0
read_hex_next:
    call getc
    li r5, 10
    beq r1, r5, read_hex_done
    bne r11, r0, read_hex_next
    li r5, 16
    bgeu r10, r5, read_hex_bad
    addi r4, r1, -48
    li r5, 9
    bgeu r5, r4, read_hex_nibble
    ori r4, r1, 0x20
    addi r4, r4, -97
    li r5, 5
    bltu r5, r4, read_hex_bad
    addi r4, r4, 10
read_hex_nibble:
    li r5, 28
    shr r6, r8, r5
    li r5, 4
    shl r9, r9, r5
    or r9, r9, r6
    shl r8, r8, r5
    or r8, r8, r4
    addi r10, r10, 1
    j read_hex_next
read_hex_bad:
    li r11, 1
    j read_hex_next
read_hex_done:
    li r5, 16
    bne r10, r5, read_hex_invalid
    bne r11, r0, read_hex_invalid
    mov r1, r8
    mov r2, r9
    li r3, 0
    j read_hex_return
read_hex_invalid:
    li r1, 0
    li r2, 0
    li r3, 1
read_hex_return:
    pop r11
    pop r10
    pop r9
    pop r8
    pop ra
    ret

; r1/r2 — младшее/старшее слова; выводятся 16 шестнадцатеричных цифр с заглавными буквами и LF
write_hex64:
    push ra
    push r8
    push r9
    push r10
    push r11
    addi sp, sp, -20
    mov r8, r1
    mov r9, r2
    li r10, 16
    addi r11, sp, 16
    stb r0, [r11]
write_hex_digit:
    li r5, 15
    and r6, r8, r5
    li r5, 10
    bltu r6, r5, write_hex_decimal
    addi r6, r6, 55
    j write_hex_store
write_hex_decimal:
    addi r6, r6, 48
write_hex_store:
    addi r11, r11, -1
    stb r6, [r11]
    li r5, 4
    shr r8, r8, r5
    li r5, 28
    shl r6, r9, r5
    or r8, r8, r6
    li r5, 4
    shr r9, r9, r5
    addi r10, r10, -1
    bne r10, r0, write_hex_digit
    mov r1, sp
    call puts
    li r1, 10
    call putc
    addi sp, sp, 20
    pop r11
    pop r10
    pop r9
    pop r8
    pop ra
    ret

; A = r2:r1, B = r4:r3, результат — r2:r1; C — перенос за бит 63
add64:
    add r1, r1, r3
    adc r2, r2, r4
    ret

; Те же регистры; C = 1, если вычитание всего числа не потребовало займа
sub64:
    sub r1, r1, r3
    sbc r2, r2, r4
    ret
