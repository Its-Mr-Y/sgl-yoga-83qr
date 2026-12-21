/* ARM64 GNU-EFI diagnostic loader. All three payloads live on our own ESP. */
#include <efi.h>
#include <efilib.h>

#ifdef SGL_MAHUA
#define TAG L"SGL12"
#define MODEL L"Yoga 83QR / Mahua 12-core"
#else
#define TAG L"SGL11"
#define MODEL L"Yoga 83QR"
#endif

/* A band below the text stays visible even on graphics-only firmware.
 * Use the current mode. No mode switch or direct framebuffer access. */
static void stripe(UINT8 red, UINT8 green, UINT8 blue)
{
    EFI_GRAPHICS_OUTPUT_PROTOCOL *gop = NULL;
    EFI_GRAPHICS_OUTPUT_BLT_PIXEL pixel = {blue, green, red, 0};
    EFI_STATUS status = EFI_NOT_FOUND;

    if (ST->ConsoleOutHandle)
        status = BS->HandleProtocol(ST->ConsoleOutHandle, &GraphicsOutputProtocol,
                                    (VOID **)&gop);
    if (EFI_ERROR(status))
        status = BS->LocateProtocol(&GraphicsOutputProtocol, NULL, (VOID **)&gop);
    if (EFI_ERROR(status) || !gop || !gop->Mode || !gop->Mode->Info)
        return;

    UINTN width = gop->Mode->Info->HorizontalResolution;
    UINTN height = gop->Mode->Info->VerticalResolution;
    if (width && height >= 8)
        gop->Blt(gop, &pixel, EfiBltVideoFill, 0, 0,
                 0, height * 3 / 4, width, height / 8, 0);
}

static EFI_STATUS stop(CHAR16 *where, EFI_STATUS status)
{
    if (ST->ConOut) {
        Print(L"\r\n" TAG L"-ERR  %s\r\n", where);
        Print(L"EFI status 0x%lX (%r)\r\n", (UINT64)status, status);
        Print(L"Returning to firmware in 20 seconds.\r\n");
    }
    stripe(255, 30, 30);
    BS->Stall(20000000);
    return EFI_ERROR(status) ? status : EFI_LOAD_ERROR;
}

/* A short read or wrong signature is a diagnostic failure. Full payload
 * integrity is checked separately by the image verifier at build time. */
static EFI_STATUS check_header(EFI_FILE_HANDLE root, CHAR16 *path,
                               UINT8 *expected, UINTN length)
{
    EFI_FILE_HANDLE file;
    UINT8 bytes[4];
    UINTN size = length;
    if (length > sizeof(bytes))
        return EFI_INVALID_PARAMETER;
    EFI_STATUS status = root->Open(root, &file, path, EFI_FILE_MODE_READ, 0);
    if (EFI_ERROR(status))
        return status;
    status = file->Read(file, &size, bytes);
    file->Close(file);
    if (EFI_ERROR(status))
        return status;
    if (size != length || CompareMem(bytes, expected, length) != 0)
        return EFI_LOAD_ERROR;
    return EFI_SUCCESS;
}

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *system)
{
    EFI_LOADED_IMAGE_PROTOCOL *self;
    EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs;
    EFI_FILE_HANDLE root;
    EFI_HANDLE child = NULL;
    UINTN exit_size = 0;
    CHAR16 *kernel = L"\\SGL.EFI";
    CHAR16 *path = L"\\YOGA.DTB";

    InitializeLib(image, system);
    if (ST->ConOut) {
        ST->ConOut->ClearScreen(ST->ConOut);
        Print(TAG L"-A  BLUE   " MODEL L" UEFI loader started\r\n");
    }
    stripe(20, 110, 255);
    BS->Stall(5000000);

    EFI_STATUS status = BS->HandleProtocol(image, &LoadedImageProtocol, (VOID **)&self);
    if (EFI_ERROR(status))
        return stop(L"Loaded image protocol", status);
    if (!self->DeviceHandle || !DevicePathFromHandle(self->DeviceHandle))
        return stop(L"Boot device path", EFI_NOT_FOUND);
    status = BS->HandleProtocol(self->DeviceHandle, &FileSystemProtocol, (VOID **)&fs);
    if (EFI_ERROR(status))
        return stop(L"Boot filesystem", status);
    status = fs->OpenVolume(fs, &root);
    if (EFI_ERROR(status))
        return stop(L"Open boot volume", status);

    status = check_header(root, path, (UINT8[]){0xd0, 0x0d, 0xfe, 0xed}, 4);
    if (!EFI_ERROR(status)) {
        path = L"\\INITRD.GZ";
        status = check_header(root, path, (UINT8[]){0x1f, 0x8b, 0x08}, 3);
    }
    if (!EFI_ERROR(status)) {
        path = kernel;
        status = check_header(root, path, (UINT8[]){'M', 'Z'}, 2);
    }
    root->Close(root);
    if (EFI_ERROR(status))
        return stop(path, status);
    if (ST->ConOut)
        Print(TAG L"-B  AMBER  DTB, initramfs and kernel headers read\r\n");
    stripe(255, 170, 0);
    BS->Stall(5000000);

    /* A full device path lets the Linux EFI stub reopen the same filesystem. */
    EFI_DEVICE_PATH *device_path = FileDevicePath(self->DeviceHandle, kernel);
    if (!device_path)
        return stop(L"Kernel device path", EFI_OUT_OF_RESOURCES);
    status = BS->LoadImage(FALSE, image, device_path, NULL, 0, &child);
    FreePool(device_path);
    if (EFI_ERROR(status)) {
        if (status == EFI_SECURITY_VIOLATION && child)
            BS->UnloadImage(child);
        return stop(L"LoadImage SGL.EFI", status);
    }
    if (ST->ConOut)
        Print(TAG L"-C  GREEN  SGL.EFI loaded. Starting Linux in 5 seconds.\r\n");
    stripe(0, 220, 90);
    BS->Stall(5000000);
    status = BS->StartImage(child, &exit_size, NULL);
    return stop(L"StartImage SGL.EFI returned", status);
}
