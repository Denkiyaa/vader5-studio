# Vader 5 Studio

Flydigi Vader 5 Pro için Linux sürücüsü ve Türkçe ayar programı.

## Kurulum (CachyOS / Arch)

1. Bu kumanda için kurulu başka sürücü varsa (vader5-pro-linux-fix, tux-invader, padctl...) önce kaldır.
2. [Son sürümü](https://github.com/Denkiyaa/vader5-studio/releases/latest) indir ve kur: `sudo pacman -U vader5-studio-1.1.1-1-any.pkg.tar.zst`
3. Alıcıyı ya da kabloyu çıkarıp yeniden tak.
4. Uygulama menüsünden **Vader 5 Studio**'yu aç. Sürücü ilk açılışta başlar ve her oturumda kendiliğinden çalışır.

Steam açıksa kurulumdan sonra yeniden başlat.

## Neler var

- Bütün tuşlar (C, Z, LM, RM, M1-M4, FN dahil) kumanda, klavye, fare ya da makroya atanabilir; turbo ve ikinci tuş katmanı
- Makrolar: elle ya da kumandadan kaydederek
- Çubuk: ölü bölge, tepki eğrisi, fare / WASD / ok tuşları / kaydırma
- Tetik: başlangıç, bitiş, anında ateş
- Gyro ile nişan alma: fare ya da çubuk olarak
- Titreşim gücü, tetik motorları, LED efektleri
- Oyuna göre kendiliğinden değişen profiller
- Pil göstergesi ve uyarısı, uyku süresi ve kumanda içi filtreler

Tuş, makro, çubuk, gyro ve profil ayarları bilgisayarda çalışır; kumandanın kendi profillerine dokunulmaz.

## Bilinen sınırlar

- 1.1.1 gerçek kumandayla değil, gerçek kayıtlardan üretilmiş sanal kumandayla denendi.
- Firmware güncellemesi yapılamaz; bunun için Windows programı gerekir.
- Oyunlar kumandayı DualSense Edge olarak görür; gyro ve arka tuşlar Steam Input'ta ayarlanabilir. PlayStation simgesi
  istemezsen "Kumanda ve Sürücü" sayfasından Xbox Elite 2'ye geçebilirsin, ama o zaman Steam gyroyu göremez.
- DualSense Edge'de LM, RM ve Turbo'nun karşılığı yok; bu tuşları Tuşlar sayfasından atayabilirsin.
- Turbo tuşu kumandadan kısa bir vuruş olarak gelir, basılı tutulamaz.
- Firmware 7.2 ve üstünde "Bölge bölge renk", "Dalga" ve "Yanıp sönme" efektleri ile kumanda içi filtreler kullanılamaz.

## Sorun olursa

    vader5-studio status
    journalctl --user -u vader5-studio -b

Oyunlarda iki kumanda görünüyorsa: "DualSense Edge" bu programın sanal kumandasıdır, onu kullan. "Generic X-Box pad"
kumandanın kendisidir ve sürücü çalışırken gizlenir. Görünmeye devam ediyorsa alıcıyı çıkarıp tak; `vader5-studio status`
çıktısında `basic_pad_hidden` değeri `true` olmalıdır.

Kaldırmak için: `systemctl --user disable --now vader5-studio`, sonra `sudo pacman -R vader5-studio`.
Ayarlar `~/.config/vader5-studio` klasöründedir.

## Geliştirme

`tests/run.sh` testleri QEMU sanal makinesinde çalıştırır, `packaging/build.sh` paketi üretir.

## Teşekkür ve lisans

GPL-3.0-or-later. DualSense Edge
tanımlayıcısı hhd projesinden (LGPL-2.1-or-later). Protokol bilgisi şu projelerin çalışmalarına dayanır: tux-invader (GPL-3.0; `tests/data` kayıtları da
oradan), OpenVader (MIT), OpenFlydigi (MIT), padctl, Vader5-Control ve SDL (zlib). Flydigi ile bağlantısı yoktur.
