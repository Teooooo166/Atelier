import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { Label } from '@/components/ui/label';

interface Item {
  id: string;
  name: string;
  category: string;
  rentalPrice: number;
  stock: number;
  status: 'Disponible' | 'Alquilado' | 'En Mantenimiento';
}

const INITIAL_INVENTORY: Item[] = [
  { id: 'ATL-001', name: 'Vestido de Noche Seda', category: 'Fiesta', rentalPrice: 120, stock: 3, status: 'Disponible' },
  { id: 'ATL-002', name: 'Traje Esmoquin Negro', category: 'Formal', rentalPrice: 95, stock: 2, status: 'Alquilado' },
  { id: 'ATL-003', name: 'Chaqueta Blazer Lino', category: 'Casual', rentalPrice: 60, stock: 5, status: 'Disponible' },
  { id: 'ATL-004', name: 'Vestido Cóctel Rojo', category: 'Fiesta', rentalPrice: 85, stock: 1, status: 'En Mantenimiento' },
  { id: 'ATL-005', name: 'Conjunto Dos Piezas Satinado', category: 'Gala', rentalPrice: 140, stock: 4, status: 'Disponible' },
];

export default function App() {
  const [inventory, setInventory] = useState<Item[]>(INITIAL_INVENTORY);
  const [search, setSearch] = useState('');
  const [openModal, setOpenModal] = useState(false);

  // Formulario de nueva prenda
  const [newItem, setNewItem] = useState({
    name: '',
    category: 'Fiesta',
    rentalPrice: '',
    stock: '',
  });

  const handleAddItem = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newItem.name || !newItem.rentalPrice || !newItem.stock) return;

    const created: Item = {
      id: `ATL-00${inventory.length + 1}`,
      name: newItem.name,
      category: newItem.category,
      rentalPrice: Number(newItem.rentalPrice),
      stock: Number(newItem.stock),
      status: 'Disponible',
    };

    setInventory([created, ...inventory]);
    setNewItem({ name: '', category: 'Fiesta', rentalPrice: '', stock: '' });
    setOpenModal(false);
  };

  const filteredItems = inventory.filter(
    (item) =>
      item.name.toLowerCase().includes(search.toLowerCase()) ||
      item.id.toLowerCase().includes(search.toLowerCase()) ||
      item.category.toLowerCase().includes(search.toLowerCase())
  );

  const availableCount = inventory.filter((i) => i.status === 'Disponible').length;
  const rentedCount = inventory.filter((i) => i.status === 'Alquilado').length;

  return (
    <div className="min-h-screen bg-slate-50 p-6 md:p-10 font-sans">
      <div className="max-w-7xl mx-auto space-y-8">
        
        {/* Header */}
        <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 bg-white p-6 rounded-xl border border-slate-200 shadow-sm">
          <div>
            <h1 className="text-3xl font-extrabold tracking-tight text-slate-900">Atelier Inventario</h1>
            <p className="text-slate-500 text-sm mt-1">Gestión integral de prendas, piezas de alquiler y control de stock</p>
          </div>

          <Dialog open={openModal} onOpenChange={setOpenModal}>
            <DialogTrigger asChild>
              <Button className="bg-slate-900 hover:bg-slate-800 text-white shadow">+ Registrar Nueva Prenda</Button>
            </DialogTrigger>
            <DialogContent className="sm:max-w-[425px]">
              <DialogHeader>
                <DialogTitle>Añadir Prenda al Inventario</DialogTitle>
              </DialogHeader>
              <form onSubmit={handleAddItem} className="space-y-4 py-2">
                <div className="space-y-1">
                  <Label htmlFor="name">Nombre de la Prenda</Label>
                  <Input
                    id="name"
                    placeholder="Ej. Vestido Largo Terciopelo"
                    value={newItem.name}
                    onChange={(e) => setNewItem({ ...newItem, name: e.target.value })}
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="category">Categoría</Label>
                  <Input
                    id="category"
                    placeholder="Fiesta, Gala, Formal..."
                    value={newItem.category}
                    onChange={(e) => setNewItem({ ...newItem, category: e.target.value })}
                  />
                </div>
                <div className="grid grid-cols-2 gap-4">
                  <div className="space-y-1">
                    <Label htmlFor="price">Precio Alquiler (€)</Label>
                    <Input
                      id="price"
                      type="number"
                      placeholder="100"
                      value={newItem.rentalPrice}
                      onChange={(e) => setNewItem({ ...newItem, rentalPrice: e.target.value })}
                    />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="stock">Stock inicial</Label>
                    <Input
                      id="stock"
                      type="number"
                      placeholder="1"
                      value={newItem.stock}
                      onChange={(e) => setNewItem({ ...newItem, stock: e.target.value })}
                    />
                  </div>
                </div>
                <Button type="submit" className="w-full mt-4">Guardar Prenda</Button>
              </form>
            </DialogContent>
          </Dialog>
        </div>

        {/* Métricas / Cards */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
          <Card className="bg-white border-slate-200 shadow-sm">
            <CardHeader className="pb-2">
              <CardTitle className="text-xs font-semibold uppercase tracking-wider text-slate-500">Total Prendas en Catálogo</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="text-3xl font-bold text-slate-900">{inventory.length}</div>
            </CardContent>
          </Card>

          <Card className="bg-white border-slate-200 shadow-sm">
            <CardHeader className="pb-2">
              <CardTitle className="text-xs font-semibold uppercase tracking-wider text-slate-500">Prendas Disponibles</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="text-3xl font-bold text-emerald-600">{availableCount}</div>
            </CardContent>
          </Card>

          <Card className="bg-white border-slate-200 shadow-sm">
            <CardHeader className="pb-2">
              <CardTitle className="text-xs font-semibold uppercase tracking-wider text-slate-500">Actualmente Alquiladas</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="text-3xl font-bold text-amber-600">{rentedCount}</div>
            </CardContent>
          </Card>
        </div>

        {/* Tabla principal */}
        <Card className="bg-white border-slate-200 shadow-sm">
          <CardHeader>
            <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
              <CardTitle className="text-lg font-bold text-slate-900">Catálogo de Alquiler</CardTitle>
              <Input
                placeholder="Buscar prenda, SKU o categoría..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="max-w-xs"
              />
            </div>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow className="border-slate-100">
                  <TableHead className="w-[110px]">SKU</TableHead>
                  <TableHead>Prenda</TableHead>
                  <TableHead>Categoría</TableHead>
                  <TableHead>Precio Alquiler</TableHead>
                  <TableHead>Unidades</TableHead>
                  <TableHead>Estado</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredItems.map((item) => (
                  <TableRow key={item.id} className="border-slate-100">
                    <TableCell className="font-mono text-xs font-semibold text-slate-600">{item.id}</TableCell>
                    <TableCell className="font-medium text-slate-900">{item.name}</TableCell>
                    <TableCell className="text-slate-600">{item.category}</TableCell>
                    <TableCell className="font-semibold text-slate-900">{item.rentalPrice} €</TableCell>
                    <TableCell className="text-slate-600">{item.stock}</TableCell>
                    <TableCell>
                      <Badge
                        className={
                          item.status === 'Disponible'
                            ? 'bg-emerald-100 text-emerald-800 hover:bg-emerald-100 border-none'
                            : item.status === 'Alquilado'
                            ? 'bg-amber-100 text-amber-800 hover:bg-amber-100 border-none'
                            : 'bg-rose-100 text-rose-800 hover:bg-rose-100 border-none'
                        }
                      >
                        {item.status}
                      </Badge>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

      </div>
    </div>
  );
}
